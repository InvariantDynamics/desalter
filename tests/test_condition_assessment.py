"""Evidence, abstention, and package tests for Phase 2A condition replay."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from refinery_sim.analytics.contracts import AssetConditionAssessment
from refinery_sim.analytics.pump_replay import (
    build_pump_condition_package,
    build_pump_condition_replay,
    write_condition_replay_package,
)
from refinery_sim.cli import main
from refinery_sim.demos.pump_incident import load_pump_incident_config, run_pump_incident
from refinery_sim.integrations.contracts import (
    AuthorityDecision,
    AuthorityDecisionValue,
    Observation,
    make_event_id,
)

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "refinery_sim" / "scenarios" / "pump_incident.yaml"


def approve(proposal):
    return AuthorityDecision(
        proposal_id=proposal.proposal_id,
        decision=AuthorityDecisionValue.ALLOW,
        actor_id="simulated-supervisor-1",
        actor_role="refinery-shift-supervisor",
        reasons=("condition replay test",),
        decided_at=proposal.created_at + timedelta(seconds=1),
    )


def approved_run(tmp_path: Path) -> Path:
    run_dir = tmp_path / "pump"
    run_pump_incident(
        load_pump_incident_config(SCENARIO),
        run_dir,
        authorizer=approve,
    )
    return run_dir


def test_four_cases_classify_or_abstain_as_contract_requires(tmp_path: Path) -> None:
    replay = build_pump_condition_replay(approved_run(tmp_path))
    assert replay.catalog.case_count == 4
    assert len(replay.frames) == 320
    assert len(replay.assessments) == 320
    assert replay.evaluation.passed_count == 4
    assert replay.evaluation.appropriate_abstention_count == 3

    actual = {
        item.case_id: (item.actual_state, item.actual_abstention_reason)
        for item in replay.evaluation.evaluations
    }
    assert actual == {
        "observed_degradation": ("degrading", None),
        "single_sensor_drift": ("unknown", "sensor_drift_suspected"),
        "telemetry_gap": ("unknown", "stale_evidence"),
        "conflicting_evidence": ("unknown", "conflicting_evidence"),
    }
    observed = replay.evaluation.evaluations[0]
    assert observed.truth_scoring_applied is True
    assert observed.truth_alignment_passed is True
    assert observed.first_degrading_time_s == 1290.0
    assert all(item.process_write_count == 0 for item in replay.assessments)


def test_stopped_asset_remains_unknown_instead_of_appearing_repaired(tmp_path: Path) -> None:
    replay = build_pump_condition_replay(approved_run(tmp_path))
    observed = [
        item
        for item in replay.assessments
        if item.case_id == "observed_degradation"
    ]
    assert observed[-1].state == "unknown"
    assert observed[-1].abstention_reason == "not_observable_while_stopped"
    assert "repair" in observed[-1].explanation


def test_fixture_measurements_preserve_operational_lineage_without_truth_leak(
    tmp_path: Path,
) -> None:
    run_dir = approved_run(tmp_path)
    replay = build_pump_condition_replay(run_dir)
    source_ids = {
        Observation.model_validate_json(line).observation_id
        for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert all(
        measurement.source_observation_id in source_ids
        for frame in replay.frames
        for measurement in frame.measurements
    )
    transformed = [
        measurement
        for frame in replay.frames
        for measurement in frame.measurements
        if measurement.fixture_transform is not None
    ]
    assert transformed
    assert all(case.uses_hidden_truth_as_input is False for case in replay.catalog.cases)

    serialized = "\n".join(
        item.model_dump_json() for item in (*replay.frames, *replay.assessments)
    )
    for hidden_field in ("bearing_wear", "seal_damage", "cavitation"):
        assert hidden_field not in serialized


def test_condition_package_is_hash_bound_deterministic_and_cli_buildable(
    tmp_path: Path,
) -> None:
    run_dir = approved_run(tmp_path)
    replay = build_pump_condition_replay(run_dir)
    first = write_condition_replay_package(replay, tmp_path / "first")
    second = write_condition_replay_package(replay, tmp_path / "second")
    assert first.manifest == second.manifest
    for relative_path, expected in first.manifest.files.items():
        path = first.out_dir / relative_path
        actual = f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"
        assert actual == expected

    direct = build_pump_condition_package(run_dir, tmp_path / "direct")
    assert direct.manifest.network_writes == 0
    assert direct.manifest.process_writes == 0
    cli_out = tmp_path / "cli"
    assert main(
        ["build-condition-demo", "--run-dir", str(run_dir), "--out", str(cli_out)]
    ) == 0
    assert (cli_out / "condition-evaluation.json").is_file()
    assert (cli_out / "manifest.json").is_file()


def test_assessment_contract_rejects_unknown_without_abstention() -> None:
    now = datetime(2026, 8, 5, tzinfo=UTC)
    with pytest.raises(ValidationError, match="unknown assessments must abstain"):
        AssetConditionAssessment(
            assessment_id=make_event_id("assessment", 1),
            case_id="telemetry_gap",
            observer_frame_id="frame.v1",
            input_frame_id=make_event_id("frame", 1),
            sequence=1,
            assessed_at=now,
            sim_time_s=30.0,
            state="unknown",
            confidence=0.25,
            uncertainty=0.75,
            abstained=False,
            evidence_refs=(make_event_id("measurement", 1),),
            source_observation_refs=("observation-1",),
            valid_until=now + timedelta(seconds=60),
            model_revision="test.v1",
            recommendation="monitor",
            explanation="test",
        )
