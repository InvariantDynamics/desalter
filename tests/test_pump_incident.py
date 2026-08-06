"""End-to-end tests for the bounded pump incident demonstration."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from refinery_sim.demos.pump_incident import load_pump_incident_config, run_pump_incident
from refinery_sim.integrations.contracts import (
    AuthorityDecision,
    AuthorityDecisionValue,
    EvidenceClass,
    ExecutionStatus,
)

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "refinery_sim" / "scenarios" / "pump_incident.yaml"


def approve(proposal):
    return AuthorityDecision(
        proposal_id=proposal.proposal_id,
        decision=AuthorityDecisionValue.ALLOW,
        actor_id="simulated-supervisor-1",
        actor_role="refinery-shift-supervisor",
        reasons=("test-only simulator approval",),
        decided_at=proposal.created_at + timedelta(seconds=1),
    )


def test_default_demo_stops_at_governed_proposal(tmp_path: Path) -> None:
    result = run_pump_incident(load_pump_incident_config(SCENARIO), tmp_path)
    assert result.summary["terminal_state"] == "awaiting_authority_decision"
    assert result.switchover_proposal is not None
    assert result.decision is None
    assert result.receipt is None
    assert result.summary["active_pumps_final"] == ["P-101"]
    assert "decision" not in result.files
    assert "receipt" not in result.files


def test_approved_demo_recovers_via_independent_observed_readback(tmp_path: Path) -> None:
    result = run_pump_incident(
        load_pump_incident_config(SCENARIO),
        tmp_path,
        authorizer=approve,
    )
    assert result.summary["terminal_state"] == "recovery_observed"
    assert result.summary["network_writes"] == 0
    assert result.summary["active_pumps_final"] == ["P-102"]
    assert result.summary["p101_condition_repaired"] is False
    assert result.receipt is not None
    assert result.receipt.status == ExecutionStatus.SUCCEEDED.value
    assert result.receipt.readback_observation_id is not None
    readback = next(
        observation
        for observation in result.observations
        if observation.observation_id == result.receipt.readback_observation_id
    )
    assert readback.provenance.evidence_class == EvidenceClass.DERIVED.value
    supporting_ids = set(readback.input_ref.split(","))
    supporting = [
        observation
        for observation in result.observations
        if observation.observation_id in supporting_ids
    ]
    assert len(supporting) == 5
    assert all(
        observation.provenance.evidence_class == EvidenceClass.OBSERVED.value
        for observation in supporting
    )
    assert all(
        observation.provenance.source_ref.endswith("pump-station-readback-1.telemetry.batch")
        for observation in supporting
    )
    assert all(observation.observed_at == readback.observed_at for observation in supporting)
    assert result.summary["readback_time_s"] > result.summary["execution_time_s"]


def test_operational_observations_do_not_leak_hidden_truth(tmp_path: Path) -> None:
    result = run_pump_incident(load_pump_incident_config(SCENARIO), tmp_path)
    observation_text = result.files["observations"].read_text(encoding="utf-8")
    assert "bearing_wear" not in observation_text
    assert "seal_damage" not in observation_text
    assert "cavitation" not in observation_text
    truth = pd.read_parquet(result.files["ground_truth"])
    assert {"bearing_wear", "seal_damage", "cavitation"}.issubset(truth.columns)


def test_demo_artifact_hashes_are_deterministic(tmp_path: Path) -> None:
    config = load_pump_incident_config(SCENARIO)
    first = run_pump_incident(config, tmp_path / "first", authorizer=approve)
    second = run_pump_incident(config, tmp_path / "second", authorizer=approve)
    assert first.summary["artifact_hashes"] == second.summary["artifact_hashes"]
    first_summary = json.loads(first.files["summary"].read_text(encoding="utf-8"))
    second_summary = json.loads(second.files["summary"].read_text(encoding="utf-8"))
    assert first_summary == second_summary
