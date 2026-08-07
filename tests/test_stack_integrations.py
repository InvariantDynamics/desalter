"""Contract tests for the side-effect-free Resonance stack integration surface."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from refinery_sim import Simulation
from refinery_sim.integrations.adapters import (
    DKM_REFINERY_OBSERVATION_SUBJECT,
    build_event_envelope,
    build_horizon_observation,
    build_observer_handoff,
    build_sensor_envelope,
    build_simulation_catalog,
    propose_operation,
)
from refinery_sim.integrations.contracts import (
    EventEnvelope,
    EvidenceClass,
    ExecutionClass,
    SourceKind,
    make_event_id,
    payload_hash,
)
from refinery_sim.integrations.schema_export import export_schemas
from refinery_sim.datalogger import schema as dataset_schema
from refinery_sim.scenarios.loader import load_scenario

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "refinery_sim" / "scenarios" / "normal_72h.yaml"
NOW = datetime(2026, 8, 5, 20, 0, tzinfo=UTC)


def accepted_handoff():
    envelope = build_sensor_envelope(
        tenant_id="resonance",
        environment_id="demo",
        sensor_id="fcc-sim",
        sequence=7,
        observed_at=NOW,
        readings={"FCC.REACTOR.T.01": 781.2},
        scope="fcc",
        labels={"unit": "K"},
    )
    return build_observer_handoff(envelope)


def accepted_observation():
    handoff = accepted_handoff()
    return build_horizon_observation(
        handoff=handoff,
        telemetry=handoff.envelope.telemetry_batch.observations[0],
        world_id="refinery-demo",
        resource_id="asset://refinery/fcc",
        signal_class="temperature",
        confidence=0.94,
        evidence_class=EvidenceClass.OBSERVED,
    )


def test_hsp_handoff_preserves_tracked_two_stage_subject_boundary() -> None:
    handoff = accepted_handoff()
    assert handoff.subject == "tenant.resonance.sensor.fcc-sim.telemetry.batch"
    assert handoff.schema_version == "hsp.observer_handoff.v1"
    assert handoff.sequence == handoff.envelope.sequence


def test_horizon_observation_has_typed_value_and_aligned_subject() -> None:
    observation = accepted_observation()
    assert observation.schema_version == "observation.v1"
    assert observation.subject_ref == "hzn.resonance.demo.observer.refinery.fcc.temperature.v1"
    assert observation.signal_class == "temperature"
    assert observation.value["measurement"] == "FCC.REACTOR.T.01"
    assert observation.provenance.evidence_class == EvidenceClass.OBSERVED.value


def test_compact_event_envelope_is_deterministic_and_dkm_addressed() -> None:
    observation = accepted_observation()
    kwargs = {
        "observation": observation,
        "experiment_id": "refinery-demo",
        "run_id": "normal-001",
        "source_id": "fcc-sim",
        "source_kind": SourceKind.SIMULATOR,
        "sim_time_ns": 60_000_000_000,
        "wall_time_ns": int(NOW.timestamp() * 1_000_000_000),
        "sequence": 7,
    }
    first = build_event_envelope(**kwargs)
    second = build_event_envelope(**kwargs)
    assert first == second
    assert first.event_id == second.event_id
    assert first.subject == DKM_REFINERY_OBSERVATION_SUBJECT
    assert first.payload_hash == payload_hash(first.payload)


def test_dense_sensor_payloads_are_rejected_from_event_metadata() -> None:
    payload = {"raw_image": "not-allowed-in-nats"}
    with pytest.raises(ValidationError, match="dense raw sensor payload"):
        EventEnvelope(
            event_id=make_event_id("bad-event"),
            experiment_id="refinery-demo",
            run_id="normal-001",
            source_id="camera-1",
            source_kind=SourceKind.SIMULATOR,
            sim_time_ns=0,
            wall_time_ns=0,
            sequence=0,
            subject=DKM_REFINERY_OBSERVATION_SUBJECT,
            payload_schema_name="camera",
            payload_schema_version="v1",
            payload_hash=payload_hash(payload),
            payload=payload,
        )


def test_simulation_exports_refinery_owned_physical_asset_catalog() -> None:
    catalog = build_simulation_catalog(
        Simulation(load_scenario(SCENARIO)),
        world_id="refinery-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=NOW,
    )
    assert catalog.interface_count == 14
    assert catalog.operation_count >= catalog.interface_count * 2
    assert all(interface.resource_class == "physical_asset" for interface in catalog.interfaces)
    assert all(interface.interface_id.startswith("refinery://") for interface in catalog.interfaces)
    assert all(
        operation.execution_class != ExecutionClass.APPROVAL_REQUIRED.value
        for interface in catalog.interfaces
        for operation in interface.operations
    )
    control_operations = [
        operation
        for interface in catalog.interfaces
        for operation in interface.operations
        if operation.mode == "control"
    ]
    assert control_operations
    assert all(
        operation.execution_class == ExecutionClass.PROPOSAL_ONLY.value
        for operation in control_operations
    )


def test_asset_catalog_hash_is_independent_of_generation_time() -> None:
    simulation = Simulation(load_scenario(SCENARIO))
    first = build_simulation_catalog(
        simulation,
        world_id="refinery-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=NOW,
    )
    second = build_simulation_catalog(
        simulation,
        world_id="refinery-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=NOW + timedelta(minutes=1),
    )
    assert first.content_hash == second.content_hash


def test_operation_proposal_expires_and_has_no_execution_side_effect() -> None:
    catalog = build_simulation_catalog(
        Simulation(load_scenario(SCENARIO)),
        world_id="refinery-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=NOW,
    )
    interface = next(
        candidate
        for candidate in catalog.interfaces
        if any(operation.interaction_id == "request-inspection" for operation in candidate.operations)
    )
    operation = next(
        operation for operation in interface.operations if operation.interaction_id == "request-inspection"
    )
    proposal = propose_operation(
        interface=interface,
        operation_id=operation.operation_id,
        requested_by="quest-operator-1",
        rationale="Obtain independent evidence for elevated vibration.",
        parameters={"inspection_mode": "visual"},
        risk_statement="Observation request only; no process actuation.",
        required_approvals=("flight-operator",),
        created_at=NOW,
        ttl=timedelta(minutes=2),
    )
    assert proposal.state == "proposed"
    assert proposal.expires_at == NOW + timedelta(minutes=2)


def test_checked_in_json_schemas_match_pydantic_models() -> None:
    paths = export_schemas(ROOT / "schemas", check=True)
    assert len(paths) == 23


@pytest.mark.parametrize("dataset_name", ["normal_72h", "fault_campaign_72h"])
def test_bundled_sample_datasets_match_the_runtime_contract(dataset_name: str) -> None:
    dataset = ROOT / "sample_data" / dataset_name
    dataset_schema.validate_sensors(pd.read_parquet(dataset / "sensors.parquet"))
    dataset_schema.validate_compositions(pd.read_parquet(dataset / "compositions.parquet"))
    dataset_schema.validate_fault_labels(pd.read_parquet(dataset / "fault_labels.parquet"))
    faults = pd.read_csv(dataset / "faults.csv")
    assert list(faults.columns) == dataset_schema.FAULTS_CSV_COLUMNS
    assert (dataset / "meta.json").is_file()
