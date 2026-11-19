"""Explicitly synthetic HSP topology from the scenario's declared flowsheet."""
from datetime import UTC, datetime
from pathlib import Path

from refinery_sim.scenarios.loader import load_scenario


def build_topology_envelopes(snapshot: dict, sensor_id: str, start_sequence: int = 1):
    config = load_scenario(Path(__file__).parents[1] / 'scenarios/normal_72h.yaml')
    observed_at = datetime.now(UTC).isoformat()
    for i in range(1, snapshot['trains'] + 1):
        train = f'T{i:03d}'
        names = {**{name: spec['type'] for name, spec in config.units.items()},
                 'FEED': 'CrudeFeed', 'STEAM': 'SteamFeed'}
        def entity_id(name):
            return f'refinery-lab/{train}_{name}'
        provenance = f'simulator://refinery-lab/{snapshot["run_id"]}/{train}'
        yield {
            'schema_version': 'hsp.v1', 'envelope_type': 'topology_delta',
            'tenant_id': 'tenant-invariant-internal', 'environment_id': 'staging',
            'sensor_id': sensor_id, 'sequence': start_sequence + i - 1, 'observed_at': observed_at,
            'topology_delta': {
                'region': 'refinery-demo', 'layer': 'refinery',
                'entities': [{'entity_id': entity_id(name), 'kind': 'refinery-unit' if name in config.units else 'refinery-feed',
                              'attributes': {'display_name': f'{train} {name}', 'unit_type': kind,
                                             'source_kind': 'simulator', 'evidence_class': 'synthetic',
                                             'run_id': snapshot['run_id'], 'train': train,
                                             'namespace': 'refinery-demo'},
                              'provenance': provenance} for name, kind in names.items()],
                'edges': [{'edge_id': f'refinery-lab/{train}/stream-{j:03d}',
                           'src_entity_id': entity_id(src), 'dst_entity_id': entity_id(dst),
                           'edge_type': 'process-stream',
                           'provenance': f'{provenance}/stream/{outlet}/{inlet}'}
                          for j, (src, outlet, dst, inlet) in enumerate(config.topology)],
            },
        }
