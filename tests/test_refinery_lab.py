"""Integration checks against real process models, not UI mock data."""
import math

import pytest
from pydantic import ValidationError

from refinery_sim.lab.runtime import LabCommand, LabConfig, LabRuntime, SCENARIOS


def command(lab, action, target='', value=None):
    lab.command(LabCommand(action=action, target=target, value=value))


def test_thousands_of_distinct_model_values_and_control_surfaces():
    lab = LabRuntime(LabConfig(trains=64))
    lab.advance(1)
    data = lab.snapshot()
    assert data['tag_count'] == 4800
    assert data['actuator_count'] == 1152
    assert data['units'] == 896
    assert len({row['tag'] for row in data['tags']}) == 4800
    assert all(math.isfinite(row['value']) for row in data['tags'])
    assert data['transport']['accepted'] == 0
    assert data['source_kind'] == 'simulator'
    assert all('ground_truth' not in row for row in data['tags'])


def test_seed_reproducibility_and_independent_instrument_noise():
    a, b = [LabRuntime(LabConfig(trains=2, seed=12)) for _ in range(2)]
    a.advance(3)
    b.advance(3)
    assert a.rows == b.rows
    values = {r['tag']: r['value'] for r in a.rows}
    assert values['T001_CDU.FURNACE.T.01'] != values['T002_CDU.FURNACE.T.01']
    previous = a.rows
    a.snapshot()
    assert a.rows is previous  # Viewing never re-samples or advances the plant.


def test_manual_control_changes_plant_and_auto_restores_pid():
    lab = LabRuntime(LabConfig(trains=1))
    tag = 'T001_CDU.FEED.VALVE.01'
    command(lab, 'actuator', tag, 20)
    lab.advance(1)
    unit = lab.sim.units['T001_CDU']
    assert unit.feed_valve == 20
    assert unit.feed().flow == 40
    assert len(lab.sim.control_loops) == len(lab.all_loops) - 1
    command(lab, 'auto', tag)
    assert len(lab.sim.control_loops) == len(lab.all_loops)
    assert tag not in lab.manual


def test_scenario_changes_actual_flow_and_clear_restores_source():
    lab = LabRuntime(LabConfig(trains=2))
    command(lab, 'scenario', 'pump-trip', 1)
    lab.advance(2)
    assert all(lab.sim.units[f'T{i:03d}_CDU'].feed().flow == 0 for i in [1, 2])
    command(lab, 'scenario', 'baseline', 0)
    lab.advance(1)
    assert lab.sim.units['T001_CDU'].feed().flow > 0
    assert all(not u.active_faults for u in lab.sim.units.values())


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_scenarios_stay_finite_and_replace_previous_fault(scenario):
    lab = LabRuntime(LabConfig(trains=1))
    command(lab, 'scenario', 'pump-trip', 1)
    command(lab, 'scenario', scenario, .7)
    lab.advance(10)
    assert all(math.isfinite(row['value']) for row in lab.rows)
    assert sum(len(u.active_faults) for u in lab.sim.units.values()) == (scenario != 'baseline')


@pytest.mark.parametrize('action,target,value', [
    ('actuator', 'T001_CDU.FEED.VALVE.01', 101),
    ('actuator', 'T001_CDU.FURNACE.T.01', 600),
    ('actuator', 'T999_CDU.FURNACE.SP.01', 600),
    ('scenario', 'unknown', .5), ('scenario', 'pump-trip', 2),
    ('speed', '', 0), ('speed', '', 1.5), ('shell', 'ls', None),
])
def test_rejects_invalid_commands_without_mutating_state(action, target, value):
    lab = LabRuntime(LabConfig(trains=1))
    before = lab.snapshot()
    with pytest.raises(ValueError):
        command(lab, action, target, value)
    assert before == lab.snapshot()


def test_contract_rejects_nonfinite_and_unbounded_capacity():
    with pytest.raises(ValidationError):
        LabCommand(action='actuator', value=float('nan'))
    with pytest.raises(ValidationError):
        LabConfig(trains=1000)


def test_hsp_transport_keeps_exact_pending_bytes_across_restart(tmp_path):
    from refinery_sim.lab.transport import HSPFeed
    lab = LabRuntime(LabConfig(trains=2))
    feed = HSPFeed(sensor_id='refinery-test', token='not-a-live-token', state_path=tmp_path / 'feed.json')
    feed.prepare(lab.snapshot())
    raw = feed.state['pending']
    lab.advance(1)
    restored = HSPFeed(sensor_id='refinery-test', token='not-a-live-token', state_path=tmp_path / 'feed.json')
    restored.prepare(lab.snapshot())
    assert restored.state['pending'] == raw
    assert 'not-a-live-token' not in (tmp_path / 'feed.json').read_text()
    import json
    envelope = json.loads(raw)
    assert envelope['sequence'] == 1
    assert envelope['tenant_id'] == 'tenant-invariant-internal'
    assert len(envelope['telemetry_batch']['observations']) == 100
    assert all(r['labels']['evidence_class'] == 'synthetic' for r in envelope['telemetry_batch']['observations'])


def test_hsp_transport_requires_matching_remote_receipt(tmp_path):
    import json
    from refinery_sim.lab.transport import HSPFeed
    lab = LabRuntime(LabConfig(trains=1))
    feed = HSPFeed(sensor_id='refinery-test', token='not-a-live-token', state_path=tmp_path / 'feed.json')
    requests = []
    class Response:
        status = 202
        def __init__(self, seq): self.seq = seq
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self, _):
            return json.dumps({'accepted': True, 'sensor_id': 'refinery-test', 'envelope_type': 'telemetry_batch', 'sequence': self.seq}).encode()
    class Opener:
        def open(self, req, timeout):
            requests.append(req.data)
            assert timeout == 5
            return Response(999 if len(requests) == 1 else 1)
    feed.opener = Opener()
    feed.deliver(lab.snapshot())
    assert feed.view()['state'] == 'unconfirmed'
    assert feed.view()['accepted'] == 0
    feed.deliver(lab.snapshot())
    assert requests[0] == requests[1]
    assert feed.view()['accepted'] == 75
    assert feed.view()['state'] == 'intake-accepted'
    assert feed.state['sequence'] == 2


def test_topology_uses_declared_process_streams_and_synthetic_provenance():
    from refinery_sim.lab.topology import build_topology_envelopes
    lab = LabRuntime(LabConfig(trains=2))
    envelopes = list(build_topology_envelopes(lab.snapshot(), 'topology-test'))
    assert len(envelopes) == 2
    assert [e['sequence'] for e in envelopes] == [1, 2]
    for e in envelopes:
        topology = e['topology_delta']
        assert len(topology['entities']) == 16  # 14 process units, two feed sources.
        assert len(topology['edges']) == 21
        ids = {n['entity_id'] for n in topology['entities']}
        assert all(edge['src_entity_id'] in ids and edge['dst_entity_id'] in ids for edge in topology['edges'])
        assert all(n['attributes']['evidence_class'] == 'synthetic' for n in topology['entities'])
        assert all(n['provenance'].startswith('simulator://') for n in topology['entities'])
