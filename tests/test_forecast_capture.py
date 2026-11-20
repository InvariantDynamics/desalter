"""Real simulator ordering tests; no hosted controls or held-out campaign seeds."""
import base64
import json
import sqlite3
from pathlib import Path
from threading import Event, Thread

import pytest
from refinery_sim.lab.forecast_capture import CaptureSession, encoded, digest
from refinery_sim.lab.runtime import LabRuntime, LabConfig


class Model:
    window_s = 30
    model_digest = 'b' * 64
    def __call__(self, samples, **kw):
        last=samples[-1]['value']
        return {'targetSimulationSeconds':kw['origin_s']+kw['horizon_s'],
                'persistence':last,'twoPointTrend':last,'windowTrend':last,
                'experimentalDampedWindowTrend':last}


def binding():
    world={'publishedWorld':{'worldId':'refinery-train-001-staging','versionId':'refinery-train-001-staging-v2','status':'published'},
           'bindings':{'refinery.hsp-observations':{'environments':{'staging':{
               'target':{'kind':'hsp_sensor','ref':'sensor-test'},
               'values':{'measurementNamePrefix':'T001_','sourceKind':'simulator','evidenceClass':'synthetic'}}}}},
           'resources':[{'resourceId':'cdu','environment':'staging','labels':{'resource_id':'refinery-lab/T001_CDU'}}]}
    raw=encoded(world);protocol=encoded({'scope':{'tenantId':'tenant-invariant-internal','environmentId':'staging',
        'worldId':'refinery-train-001-staging','worldVersionId':'refinery-train-001-staging-v2',
        'worldVersionDigest':digest(raw),'observationSensorId':'sensor-test'}})
    return raw,protocol


def session(tmp_path,model=None,lab=None):
    raw,p=binding();lab=lab or LabRuntime(LabConfig(trains=1,seed=42))
    return CaptureSession(lab=lab,database=tmp_path/'capture.sqlite',world_raw=raw,expected_world_digest=digest(raw),
                          protocol_raw=p,expected_protocol_digest=digest(p),model=model or Model())


def test_real_clock_forecast_receipt_precedes_future_observation_and_outcome(tmp_path):
    c=session(tmp_path)
    assert c.db.execute('PRAGMA journal_mode').fetchone()[0]=='wal'
    assert c.db.execute('PRAGMA synchronous').fetchone()[0]==2
    c.advance(30)
    receipt=c.issue('CDU_T',300)
    assert c._objects('OUTCOME') == []
    c.advance(300)
    forecast=c._objects('FORECAST')[0];outcome=c._objects('OUTCOME')[0]
    source=next(r for r in c._objects('SOURCE') if r[1]==outcome[2]['sourceEventDigest'])
    assert forecast[0]<receipt['sequence']<source[0]<outcome[0]
    assert forecast[2]['issuedAtSimulationTimeNs']==30_000_000_000
    assert outcome[2]['targetSimulationTimeNs']==330_000_000_000
    assert receipt['payload']['confirmedAtWall']<outcome[2]['observedAtWall']
    assert c._objects('OUTCOME')[0][2]['value']==next(r['value'] for r in source[2]['measurements'] if r['metric']=='T001_CDU.FURNACE.T.01')
    c.close()


def test_restart_readback_retains_scope_and_refuses_new_simulator_episode(tmp_path):
    c=session(tmp_path);c.advance(30);c.issue('CDU_F',300);lab=c.lab;c.close()
    c=session(tmp_path,lab=lab);assert len(c._objects('FORECAST_RECEIPT'))==1;c.advance(300)
    assert len(c._objects('OUTCOME'))==1;c.close()
    with pytest.raises(ValueError,match='binding/run/model'):session(tmp_path)


def test_unknown_world_and_unavailable_primary_targets_fail_closed(tmp_path):
    c=session(tmp_path)
    with pytest.raises(ValueError,match='complete past window'):c.issue('CDU_T',300)
    with pytest.raises(ValueError,match='scoped structural producer'):c.issue('K15',900)
    with pytest.raises(ValueError,match='scoped structural producer'):c.issue('CDU_T',-1)
    assert c._objects('FORECAST')==[];c.close()


def test_clock_change_during_model_cannot_backdate_a_forecast(tmp_path):
    class BadModel(Model):
        def __call__(self,samples,**kw):
            c.lab.advance(600)  # illicit same-thread mutation bypassing producer
            return super().__call__(samples,**kw)
    c=session(tmp_path,BadModel());c.advance(30)
    with pytest.raises(ValueError,match='clock changed'):c.issue('CDU_T',300)
    assert c._objects('FORECAST')==[];assert c.failed;c.close()


def test_simulator_advancement_waits_for_durable_issue_barrier(tmp_path):
    entered,attempted,finished=Event(),Event(),Event()
    class HeldModel(Model):
        def __call__(self,samples,**kw):
            entered.set();assert attempted.wait(2);assert not finished.is_set()
            return super().__call__(samples,**kw)
    c=session(tmp_path,HeldModel());c.advance(30)
    def advance():
        assert entered.wait(2);attempted.set();c.advance();finished.set()
    worker=Thread(target=advance);worker.start();receipt=c.issue('CDU_T',300);worker.join(3)
    assert finished.is_set();assert receipt['payload']['confirmedAtSimulationTimeNs']==30_000_000_000
    assert c.lab.sim.t==31;c.close()


def test_duplicate_issuance_is_not_overwritten_and_latches_failure(tmp_path):
    c=session(tmp_path);c.advance(30);c.issue('CDU_T',300)
    with pytest.raises(sqlite3.IntegrityError):c.issue('CDU_T',300)
    assert len(c._objects('FORECAST'))==1;assert c.failed;c.close()


def test_forged_orphan_forecast_cannot_become_outcome(tmp_path):
    c=session(tmp_path);c.advance(30);c.issue('CDU_T',300)
    # Immutable receipt cannot be deleted even through a direct SQL statement.
    with pytest.raises(sqlite3.IntegrityError,match='immutable'):c.db.execute("DELETE FROM events WHERE kind='FORECAST_RECEIPT'")
    c.close()


def test_conflicting_same_clock_values_and_unobserved_clock_gap_halt_capture(tmp_path):
    c=session(tmp_path);c.lab.rows[0] = dict(c.lab.rows[0])
    row=next(r for r in c.lab.rows if r['tag']=='T001_CDU.FURNACE.T.01');row['value']+=1
    with pytest.raises(ValueError,match='conflicting'):c.observe()
    assert c.failed;c.close()
    c=session(tmp_path/'other');c.lab.advance(10)
    with pytest.raises(ValueError,match='gap or clock reset'):c.observe()
    c.close()


def test_journal_hash_chain_detects_tamper(tmp_path):
    c=session(tmp_path);c.advance(2);assert c.audit()['events']==4
    exported=c.export();assert exported['executionAuthorized'] is False
    assert json.loads(base64.b64decode(exported['events'][0]['payloadBase64']))['sourceClass']=='DIRECT_SIMULATOR_PRODUCER_NOT_HSP_ADMISSION'
    c.db.execute('DROP TRIGGER immutable_events_update')
    c.db.execute("UPDATE events SET payload=? WHERE sequence=2",(b'{}',))
    with pytest.raises(ValueError,match='chain'):c.audit()
    c.close()


def test_failure_after_forecast_commit_before_receipt_halts_and_cannot_reopen(tmp_path,monkeypatch):
    c=session(tmp_path);c.advance(30);original=c._append
    def fail_receipt(kind,*args,**kwargs):
        if kind=='FORECAST_RECEIPT':raise OSError('simulated receipt fsync failure')
        return original(kind,*args,**kwargs)
    monkeypatch.setattr(c,'_append',fail_receipt)
    with pytest.raises(OSError,match='fsync'):c.issue('CDU_T',300)
    assert len(c._objects('FORECAST'))==1 and not c._objects('FORECAST_RECEIPT')
    assert c.failed
    with pytest.raises(ValueError,match='halted'):c.advance()
    lab=c.lab;c.close()
    with pytest.raises(ValueError,match='orphan'):session(tmp_path,lab=lab)


def test_unrelated_database_is_not_migrated_or_reused(tmp_path):
    db=sqlite3.connect(tmp_path/'capture.sqlite');db.execute('CREATE TABLE unrelated(value TEXT)');db.commit();db.close()
    with pytest.raises(ValueError,match='dedicated capture database'):session(tmp_path)
    db=sqlite3.connect(tmp_path/'capture.sqlite')
    assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[('unrelated',)]
    db.close()


def derived_session(tmp_path):
    raw,p=binding();spec=json.loads(p);spec['producer']={'id':'horizon.train001-cdu-kan-gradnorm-residual.v1'};p=encoded(spec)
    lab=LabRuntime(LabConfig(trains=1,seed=42))
    class Producer:
        scope={k:spec['scope'][k] for k in ('tenantId','environmentId','worldId','worldVersionId','worldVersionDigest')}
        run_id=lab.run_id
        checkpoint_digest='d'*64
        calls=0
        def observe(self,**kwargs):
            self.calls+=1
            assert kwargs['scope']==self.scope and kwargs['run_id']==self.run_id
            assert len(kwargs['values'])==3
            return {'curvature_mean':.4,'uncertainty_mean':.1}
    producer=Producer()
    capture=CaptureSession(lab=lab,database=tmp_path/'capture.sqlite',world_raw=raw,expected_world_digest=digest(raw),
        protocol_raw=p,expected_protocol_digest=digest(p),model=Model(),structural_producer=producer)
    return capture,producer


def test_scoped_primary_index_capture_precedes_exact_future_outcome(tmp_path):
    c,producer=derived_session(tmp_path);c.advance(30)
    calls=producer.calls;c.observe();assert producer.calls==calls
    with pytest.raises(ValueError,match='horizon mismatch'):c.issue('K15',300)
    receipt=c.issue('K15',900);assert not c._objects('OUTCOME')
    c.advance(900)
    outcome=c._objects('OUTCOME')[0]
    assert outcome[2]['metric']=='curvature_mean' and outcome[2]['value']==.4
    assert receipt['sequence']<outcome[0] and outcome[2]['targetSimulationTimeNs']==930_000_000_000
    assert c._objects('BINDING')[0][2]['producerCheckpointDigest']=='d'*64
    c.close()


def test_changed_pressure_at_same_coordinate_cannot_reuse_derived_source(tmp_path):
    c,_=derived_session(tmp_path)
    next(r for r in c.lab.rows if r['tag']=='T001_CDU.FEED.P.01')['value']+=1
    with pytest.raises(ValueError,match='conflicting'):c.observe()
    assert c.failed;c.close()
