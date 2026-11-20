"""Opt-in local prospective capture over the real laboratory clock.

No network transport, hosted route or authority is created. World bytes must be
supplied from the existing publication owner. This is application ordering on a
private local SQLite journal, not remotely attested or tamper-proof evidence.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import sqlite3
import subprocess
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

WORLD_ID = 'refinery-train-001-staging'
WORLD_VERSION = 'refinery-train-001-staging-v2'
TENANT = 'tenant-invariant-internal'
ENVIRONMENT = 'staging'
DOMAIN = b'horizon-dual-clock-event-v2\x00'
TARGETS = {
    'CDU_T': ('T001_CDU.FURNACE.T.01', 'K'),
    'CDU_F': ('T001_CDU.FEED.FLOW.01', 'kg/s'),
}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def wall():
    return datetime.now(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def nanos(seconds):
    value = Decimal(str(seconds)) * 1_000_000_000
    if not value.is_finite() or value != value.to_integral_value() or not 0 <= value <= 2**63-1:
        raise ValueError('exact nonnegative int64 simulation nanoseconds required')
    return int(value)


def parse(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON field')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


def event_digest(sequence, kind, key, run, sim, recorded, previous, payload):
    fields = [str(sequence), kind, key, run, str(sim), recorded, previous]
    if any('\0' in value for value in fields):
        raise ValueError('invalid event header')
    return digest(DOMAIN + '\0'.join(fields).encode() + b'\0' + payload)


class TemporalExecutable:
    """A pinned artifact of Orion's existing temporal model, no shell command."""
    def __init__(self, binary: Path, expected_digest: str, window_s=300, damping_s=900):
        self.binary = binary.resolve()
        self.expected_digest = expected_digest
        self.window_s, self.damping_s = window_s, damping_s
        if digest(self.binary.read_bytes()) != expected_digest:
            raise ValueError('temporal executable artifact mismatch')
        self.model_digest = digest(encoded({'method': 'horizon.univariate-damped-trend.experimental.v1',
                                          'binary': expected_digest, 'windowSeconds': window_s,
                                          'dampingSeconds': damping_s, 'minSamples': 30, 'maxGapSeconds': 2}))

    def __call__(self, samples, *, run_id, subject, origin_s, origin_wall, horizon_s):
        if digest(self.binary.read_bytes()) != self.expected_digest:
            raise ValueError('temporal executable changed')
        request = {'schemaVersion': 'horizon.temporal-reference-request.v1', 'samples': samples,
                   'request': {'RunID': run_id, 'Subject': subject, 'OriginSimulationSeconds': origin_s,
                               'OriginWall': origin_wall, 'HorizonSeconds': horizon_s,
                               'WindowSeconds': self.window_s, 'DampingSeconds': self.damping_s,
                               'MinSamples': 30, 'MaxGapSeconds': 2}}
        result = subprocess.run([str(self.binary)], input=encoded(request), capture_output=True, timeout=5, check=True)
        if len(result.stdout) > 65536:
            raise ValueError('oversized temporal result')
        return parse(result.stdout)


class CaptureSession:
    """One explicitly bounded source run; all capture/advance uses lab.lock.

    The methods obtain clocks and observations themselves. There is no public
    operation accepting a caller's claimed origin or an arbitrary outcome value.
    Reopen only with the same live source run; a simulator restart needs a new DB.
    """
    def __init__(self, *, lab, database: Path, world_raw: bytes, expected_world_digest: str,
                 protocol_raw: bytes, expected_protocol_digest: str, model, mode='MECHANISM_SMOKE_ONLY', structural_producer=None):
        if mode != 'MECHANISM_SMOKE_ONLY' or lab.config.seed != 42 or lab.config.trains != 1:
            raise ValueError('this entrypoint permits only the one-train seed-42 smoke, not a campaign')
        if digest(world_raw) != expected_world_digest or digest(protocol_raw) != expected_protocol_digest:
            raise ValueError('publication/protocol artifact mismatch')
        world, protocol = parse(world_raw), parse(protocol_raw)
        published = world['publishedWorld']
        if (published['worldId'], published['versionId'], published['status']) != (WORLD_ID, WORLD_VERSION, 'published'):
            raise ValueError('published Train 001 v2 required')
        scope = {key: protocol['scope'][key] for key in ['tenantId','environmentId','worldId','worldVersionId','worldVersionDigest']}
        if scope != {'tenantId': TENANT, 'environmentId': ENVIRONMENT, 'worldId': WORLD_ID,
                     'worldVersionId': WORLD_VERSION, 'worldVersionDigest': expected_world_digest}:
            raise ValueError('exact existing OFS EvidenceScope required')
        binding = world['bindings']['refinery.hsp-observations']['environments'][ENVIRONMENT]
        if (binding['target']['kind'], binding['target']['ref'], binding['values']['measurementNamePrefix'],
            binding['values']['sourceKind'], binding['values']['evidenceClass']) != (
                'hsp_sensor', protocol['scope']['observationSensorId'], 'T001_', 'simulator', 'synthetic'):
            raise ValueError('registered Train 001 observation binding required')
        resource = next((r for r in world['resources'] if r['labels'].get('resource_id') == 'refinery-lab/T001_CDU'), None)
        if not resource or resource['environment'] != ENVIRONMENT:
            raise ValueError('CDU resource crosswalk missing')
        self.lab, self.path, self.model = lab, database, model
        self.run_id, self.scope, self.resource = lab.run_id, scope, resource['resourceId']
        self.world_raw, self.protocol_raw, self.protocol_digest = world_raw, protocol_raw, expected_protocol_digest
        self.failed = False
        self.structural_producer = structural_producer
        self.targets = dict(TARGETS)
        if structural_producer is not None:
            if (structural_producer.scope != scope or structural_producer.run_id != lab.run_id
                    or protocol.get('producer', {}).get('id') not in {'horizon.train001-cdu-kan-gradnorm-residual.v1','horizon.train001-cdu-kan-gradnorm-residual.v2'}):
                raise ValueError('scoped producer binding mismatch')
            if database.exists():
                raise ValueError('derived producer state requires a fresh journal')
            self.targets.update({'K15': ('curvature_mean','structural-index'),
                                 'K60': ('curvature_mean','structural-index'),
                                 'U30': ('uncertainty_mean','index-not-calibrated-variance')})
        database.parent.mkdir(parents=True, exist_ok=True)
        if not database.exists():
            fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600); os.close(fd)
        self.db = sqlite3.connect(database, isolation_level=None, check_same_thread=False, timeout=5)
        tables={r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if tables and tables!={'events','forecast_due'}:
            self.db.close();raise ValueError('not a dedicated capture database')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA fullfsync=ON')  # requests F_FULLFSYNC on macOS
        if self.db.execute('PRAGMA journal_mode').fetchone()[0]!='wal' or self.db.execute('PRAGMA synchronous').fetchone()[0]!=2:
            self.db.close();raise ValueError('WAL/FULL capture durability configuration unavailable')
        self.db.execute('CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, object_key TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL, sim_ns INTEGER NOT NULL, recorded_wall TEXT NOT NULL, previous_digest TEXT NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL UNIQUE)')
        self.db.execute('CREATE INDEX IF NOT EXISTS event_clock ON events(kind,sim_ns)')
        self.db.execute('CREATE TABLE IF NOT EXISTS forecast_due (event_sequence INTEGER PRIMARY KEY, target_ns INTEGER NOT NULL, forecast_digest TEXT NOT NULL UNIQUE)')
        self.db.execute('CREATE INDEX IF NOT EXISTS due_target ON forecast_due(target_ns)')
        self.db.executescript("CREATE TRIGGER IF NOT EXISTS immutable_events_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'immutable event'); END; CREATE TRIGGER IF NOT EXISTS immutable_events_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'immutable event'); END;")
        with self.lab.lock:
            head = self.db.execute('SELECT payload FROM events WHERE sequence=1').fetchone()
            metadata = {'schemaVersion': 'horizon.dual-clock-binding.v2', 'scope': self.scope, 'runId': self.run_id,
                        'sensorId': binding['target']['ref'], 'resourceId': self.resource,
                        'worldArtifactDigest': expected_world_digest, 'protocolDigest': expected_protocol_digest,
                        'modelDigest': model.model_digest, 'mode': mode,
                        'sourceClass': 'DIRECT_SIMULATOR_PRODUCER_NOT_HSP_ADMISSION',
                        'evidenceClass': 'LOCAL_SIMULATOR_ORDERING_NOT_REMOTE_ATTESTED'}
            if structural_producer is not None:
                metadata['producerId'] = protocol['producer']['id']
                metadata['producerCheckpointDigest'] = structural_producer.checkpoint_digest
            if head:
                if parse(head[0]) != metadata:
                    self.db.close(); raise ValueError('capture binding/run/model changed; new database required')
                self.audit()
                if self.db.execute("SELECT 1 FROM events f LEFT JOIN events r ON r.object_key=('receipt:' || f.digest) WHERE f.kind='FORECAST' AND r.sequence IS NULL LIMIT 1").fetchone():
                    self.db.close();raise ValueError('orphan forecast lacks durable receipt; reviewed reconciliation required')
            else:
                self._append('BINDING', 'binding', nanos(lab.sim.t), metadata)
            self.observe()

    def close(self):
        self.db.close()

    def _clock(self):
        if self.failed or self.lab.run_id != self.run_id:
            raise ValueError('capture halted or source episode changed')
        return nanos(self.lab.sim.t)

    def _append(self, kind, key, sim, payload):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            head = self.db.execute('SELECT sequence,digest,recorded_wall FROM events ORDER BY sequence DESC LIMIT 1').fetchone()
            seq, previous, recorded = (head[0]+1 if head else 1), (head[1] if head else '0'*64), wall()
            if head and recorded < head[2]:
                raise ValueError('wall clock moved backwards')
            raw = encoded(payload)
            hashed = event_digest(seq, kind, key, self.run_id, sim, recorded, previous, raw)
            self.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)', (seq,kind,key,self.run_id,sim,recorded,previous,raw,hashed))
            if kind == 'FORECAST':
                self.db.execute('INSERT INTO forecast_due VALUES (?,?,?)', (seq,payload['targetSimulationTimeNs'],hashed))
            self.db.execute('COMMIT')  # synchronous=FULL; receipt is a separate later commit.
            stored = self.db.execute('SELECT payload,digest FROM events WHERE sequence=?', (seq,)).fetchone()
            if stored != (raw, hashed):
                raise ValueError('durable event readback mismatch')
            return {'sequence':seq,'digest':hashed,'payload':payload,'recordedAtWall':recorded}
        except BaseException:
            if self.db.in_transaction: self.db.execute('ROLLBACK')
            self.failed = True
            raise

    def _objects(self, kind):
        return [(seq,dig,parse(raw)) for seq,dig,raw in self.db.execute('SELECT sequence,digest,payload FROM events WHERE kind=? ORDER BY sequence',(kind,))]

    def observe(self):
        with self.lab.lock:
            sim = self._clock()
            readings = {row['tag']: row for row in self.lab.rows}
            values=[]
            for metric,unit in TARGETS.values():
                row=readings[metric]
                if row['kind']!='sensor' or row['train']!='T001' or row['uom']!=unit or not math.isfinite(row['value']):
                    raise ValueError('source measurement rejected')
                values.append({'resourceId':self.resource,'metric':metric,'unit':unit,'value':row['value']})
            if self.structural_producer is not None:
                pressure=readings['T001_CDU.FEED.P.01']
                if pressure['uom']!='kPa' or pressure['kind']!='sensor' or not math.isfinite(pressure['value']):
                    self.failed=True; raise ValueError('pressure source rejected')
                values.append({'resourceId':self.resource,'metric':pressure['tag'],'unit':'kPa','value':pressure['value']})
            existing=self.db.execute('SELECT payload FROM events WHERE object_key=?',('source:'+str(sim),)).fetchone()
            if existing:
                if parse(existing[0])['measurements'][:len(values)]!=values:
                    self.failed=True;raise ValueError('conflicting measurements at same simulation coordinate')
                return
            prior=self.db.execute("SELECT MAX(sim_ns) FROM events WHERE kind='SOURCE'").fetchone()[0]
            if prior is not None and sim!=prior+1_000_000_000:
                self.failed=True;raise ValueError('canonical one-second source gap or clock reset')
            available=wall()
            if self.structural_producer is not None:
                produced=self.structural_producer.observe(scope=self.scope,run_id=self.run_id,
                    simulation_second=sim//1_000_000_000,
                    observed_at_wall_ns=int(Decimal(str(datetime.fromisoformat(available.replace('Z','+00:00')).timestamp()))*1_000_000_000),
                    values=[r['value'] for r in values],source_digest=digest(encoded(values)))
                for metric,unit in [('curvature_mean','structural-index'),('uncertainty_mean','index-not-calibrated-variance')]:
                    value=produced[metric]
                    if not math.isfinite(value) or not 0<=value<=1:
                        self.failed=True; raise ValueError('invalid derived index')
                    values.append({'resourceId':self.resource,'metric':metric,'unit':unit,'value':value})
            self._append('SOURCE','source:'+str(sim),sim,{'schemaVersion':'horizon.dual-clock-source.v2',
                         'scope':self.scope,'runId':self.run_id,'simulationTimeNs':sim,
                         'observedAtWall':available,'availableAtWall':available,'measurements':values})

    def advance(self, steps=1):
        if type(steps) is not int or not 1<=steps<=86400: raise ValueError('bounded step count required')
        with self.lab.lock:
            self._clock()
            try:
                for _ in range(steps):
                    self.lab.advance(1)  # fixed source observation schedule, independent of UI speed
                    self.observe()
                    self._resolve()
            except BaseException:
                self.failed=True
                raise

    def issue(self, target_id, horizon_seconds):
        if target_id not in self.targets or horizon_seconds not in (300,900,1800,3600):
            raise ValueError('supported process target/horizon required; scoped structural producer not yet available')
        if target_id in {'K15','K60','U30'} and horizon_seconds!={'K15':900,'K60':3600,'U30':1800}[target_id]:
            raise ValueError('primary target horizon mismatch')
        with self.lab.lock:
            origin=self._clock();self.observe();issued_wall=wall()
            metric,unit=self.targets[target_id];window=nanos(self.model.window_s)
            sources=[]
            for seq,hashed,raw in self.db.execute(
                    "SELECT sequence,digest,payload FROM events WHERE kind='SOURCE' AND sim_ns BETWEEN ? AND ? ORDER BY sim_ns",(origin-window,origin)):
                point=parse(raw)
                if origin-window<=point['simulationTimeNs']<=origin:
                    row=next(r for r in point['measurements'] if r['metric']==metric)
                    sources.append((seq,hashed,{'runId':self.run_id,'subject':metric,
                        'simulationSeconds':point['simulationTimeNs']/1e9,'observedAt':point['observedAtWall'],
                        'availableAt':point['availableAtWall'],'value':row['value']}))
            if len(sources)<30 or nanos(sources[0][2]['simulationSeconds'])!=origin-window or nanos(sources[-1][2]['simulationSeconds'])!=origin:
                raise ValueError('complete past window and at least 30 distinct observations required')
            result=self.model([r[2] for r in sources],run_id=self.run_id,subject=metric,
                              origin_s=origin/1e9,origin_wall=issued_wall,horizon_s=horizon_seconds)
            target=origin+nanos(horizon_seconds)
            if self._clock()!=origin or result['targetSimulationSeconds']!=target/1e9:
                self.failed=True;raise ValueError('source clock changed during model or target mismatch')
            for key in ['persistence','twoPointTrend','windowTrend','experimentalDampedWindowTrend']:
                if type(result[key]) not in (int,float) or not math.isfinite(result[key]):raise ValueError('nonfinite forecast')
            feature_digests=[r[1] for r in sources]
            features=digest(b'horizon-feature-prefix-v2\0'+''.join(feature_digests).encode())
            identity=digest(encoded([self.scope,self.run_id,metric,origin,target,self.model.model_digest,self.protocol_digest]))
            forecast=self._append('FORECAST','forecast:'+identity,origin,{
                'schemaVersion':'horizon.world-forecast.v2','scope':self.scope,'runId':self.run_id,
                'resourceId':self.resource,'targetId':target_id,'metric':metric,'unit':unit,
                'originSimulationTimeNs':origin,'issuedAtSimulationTimeNs':self._clock(),
                'targetSimulationTimeNs':target,'originWall':issued_wall,
                'featureEventDigests':feature_digests,'featureDigest':features,
                'modelDigest':self.model.model_digest,'protocolDigest':self.protocol_digest,
                'modelClass':'EXPERIMENTAL_UNIVARIATE_NOT_DKM','predictions':{k:result[k] for k in ['persistence','twoPointTrend','windowTrend','experimentalDampedWindowTrend']}})
            try:
                # No simulator advancement can occur between forecast commit and receipt commit.
                confirmed=wall()
                if self._clock()!=origin or self._clock()>=target:
                    self.failed=True;raise ValueError('target elapsed before durable receipt')
                return self._append('FORECAST_RECEIPT','receipt:'+forecast['digest'],origin,{
                    'schemaVersion':'horizon.forecast-durable-receipt.v2','forecastDigest':forecast['digest'],
                    'forecastSequence':forecast['sequence'],'confirmedAtWall':confirmed,
                    'confirmedAtSimulationTimeNs':self._clock(),'scope':self.scope,'runId':self.run_id,
                    'evidenceClass':'LOCAL_SIMULATOR_ORDERING_NOT_REMOTE_ATTESTED'})
            except BaseException:
                self.failed=True
                raise

    def _resolve(self):
        sim=self._clock()
        source=self.db.execute("SELECT sequence,digest,payload FROM events WHERE object_key=?",('source:'+str(sim),)).fetchone()
        if not source:return
        observed=parse(source[2])
        due=self.db.execute('SELECT e.sequence,e.digest,e.payload FROM events e JOIN forecast_due f ON f.event_sequence=e.sequence WHERE f.target_ns=? ORDER BY e.sequence',(sim,)).fetchall()
        for sequence,forecast_digest,raw in due:
            f=parse(raw)
            if not self.db.execute('SELECT 1 FROM events WHERE object_key=?',('outcome:'+forecast_digest,)).fetchone():
                stored=self.db.execute('SELECT sequence,digest,payload FROM events WHERE object_key=?',('receipt:'+forecast_digest,)).fetchone()
                receipt=(stored[0],stored[1],parse(stored[2])) if stored else None
                if not receipt or not sequence<receipt[0]<source[0] or receipt[2]['confirmedAtWall']>=observed['observedAtWall']:
                    self.failed=True;raise ValueError('forecast was not durably confirmed before observed outcome')
                measured=next(r for r in observed['measurements'] if (r['metric'],r['unit'],r['resourceId'])==(f['metric'],f['unit'],f['resourceId']))
                self._append('OUTCOME','outcome:'+forecast_digest,sim,{
                    'schemaVersion':'horizon.world-outcome.v2','scope':self.scope,'runId':self.run_id,
                    'forecastDigest':forecast_digest,'receiptDigest':receipt[1],
                    'sourceEventDigest':source[1],'targetSimulationTimeNs':sim,
                    'observedAtWall':observed['observedAtWall'],'availableAtWall':observed['availableAtWall'],
                    'metric':f['metric'],'unit':f['unit'],'resourceId':f['resourceId'],'value':measured['value'],
                    'resolver':'exact-canonical-sensor-sample.v2'})

    def export(self):
        with self.lab.lock:
            self.audit()
            entries=[]
            for seq,kind,key,run,sim,recorded,previous,raw,hashed in self.db.execute('SELECT * FROM events ORDER BY sequence'):
                entries.append({'sequence':seq,'kind':kind,'key':key,'runId':run,'simulationTimeNs':sim,
                                'recordedAtWall':recorded,'previousDigest':previous,'payloadBase64':base64.b64encode(raw).decode(),'digest':hashed})
            return {'schemaVersion':'horizon.dual-clock-export.v2','worldArtifactBase64':base64.b64encode(self.world_raw).decode(),
                    'protocolArtifactBase64':base64.b64encode(self.protocol_raw).decode(),'events':entries,
                    'authority':'NO_AUTHORITY','executionAuthorized':False}

    def audit(self):
        previous='0'*64;last_wall='';count=0
        for seq,kind,key,run,sim,recorded,prev,raw,hashed in self.db.execute('SELECT * FROM events ORDER BY sequence'):
            count+=1
            if seq!=count or prev!=previous or recorded<last_wall or run!=self.run_id or hashed!=event_digest(seq,kind,key,run,sim,recorded,prev,raw):
                raise ValueError('journal chain or source binding invalid')
            previous,last_wall=hashed,recorded
        return {'events':count,'headDigest':previous,'mode':'MECHANISM_SMOKE_ONLY'}
