"""End-to-end tests for the pump-train DCS operator package."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from refinery_sim.cli import main
from refinery_sim.dcs.contracts import DcsPackageManifest
from refinery_sim.dcs.pump_adapter import build_pump_dcs_package
from refinery_sim.demos.pump_incident import load_pump_incident_config, run_pump_incident
from refinery_sim.integrations.contracts import AuthorityDecision, AuthorityDecisionValue

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "refinery_sim" / "scenarios" / "pump_incident.yaml"


def approve(proposal):
    return AuthorityDecision(
        proposal_id=proposal.proposal_id,
        decision=AuthorityDecisionValue.ALLOW,
        actor_id="simulated-supervisor-1",
        actor_role="refinery-shift-supervisor",
        reasons=("DCS package test",),
        decided_at=proposal.created_at + timedelta(seconds=1),
    )


def test_approved_dcs_package_is_read_only_complete_and_traceable(tmp_path: Path) -> None:
    run_dir = tmp_path / "pump"
    out_dir = tmp_path / "dcs"
    run_pump_incident(
        load_pump_incident_config(SCENARIO), run_dir, authorizer=approve
    )
    result = build_pump_dcs_package(run_dir, out_dir)

    assert result.manifest.mode == "approved"
    assert result.manifest.read_only_hmi is True
    assert result.manifest.network_writes == 0
    assert result.manifest.tag_count == 17
    assert result.manifest.snapshot_count == 80
    assert result.manifest.alarm_count == 5
    assert all(len(snapshot.values) == 17 for snapshot in result.snapshots)
    assert all(snapshot.quality == "good" for snapshot in result.snapshots)

    event_messages = [event.message for event in result.sequence_events]
    assert event_messages.index("Switchover proposal created") < event_messages.index(
        "Switchover decision: allow"
    ) < event_messages.index("Simulator-only switchover succeeded")

    historian = pd.read_parquet(result.files["historian"])
    assert historian.shape == (1360, 10)
    assert set(historian["quality"]) == {"good"}
    assert historian.groupby("sequence")["tag_id"].nunique().eq(17).all()

    operator_data = result.files["operator_data"].read_text(encoding="utf-8")
    console = result.files["operator_console"].read_text(encoding="utf-8")
    for hidden_truth_field in ("bearing_wear", "seal_damage", "cavitation"):
        assert hidden_truth_field not in operator_data
        assert hidden_truth_field not in console
    assert "__DCS_DATA__" not in console
    assert "Read-only · no network control" in console
    assert "Direct start/stop unavailable" in console
    assert "Condition assessment" in console
    assert "Evidence-bound · read-only · abstention visible" in console
    operator_projection = json.loads(operator_data)
    assert len(operator_projection["condition_replay"]["cases"]) == 4
    assert len(operator_projection["condition_replay"]["assessments"]) == 320
    assert result.files["condition_evaluation"].is_file()
    assert result.files["condition_frames"].is_file()

    manifest = DcsPackageManifest.model_validate_json(
        result.files["manifest"].read_text(encoding="utf-8")
    )
    for relative_path, expected_digest in manifest.files.items():
        digest = f"sha256:{hashlib.sha256((out_dir / relative_path).read_bytes()).hexdigest()}"
        assert digest == expected_digest


def test_proposal_only_package_exposes_governance_without_execution(tmp_path: Path) -> None:
    run_dir = tmp_path / "pump"
    out_dir = tmp_path / "dcs"
    run_pump_incident(load_pump_incident_config(SCENARIO), run_dir)
    result = build_pump_dcs_package(run_dir, out_dir)
    data = json.loads(result.files["operator_data"].read_text(encoding="utf-8"))

    assert result.manifest.mode == "proposal_only"
    assert data["switchover_proposal"]["state"] == "proposed"
    assert data["authority_decision"] is None
    assert data["execution_receipt"] is None
    assert data["metadata"]["read_only"] is True
    assert data["metadata"]["network_writes"] == 0
    assert len(data["condition_replay"]["cases"]) == 4


def test_dcs_outputs_are_deterministic_and_cli_builds_them(tmp_path: Path) -> None:
    run_dir = tmp_path / "pump"
    run_pump_incident(
        load_pump_incident_config(SCENARIO), run_dir, authorizer=approve
    )
    first = build_pump_dcs_package(run_dir, tmp_path / "first")
    second = build_pump_dcs_package(run_dir, tmp_path / "second")
    assert first.manifest.files == second.manifest.files
    assert first.manifest.package_id == second.manifest.package_id

    cli_out = tmp_path / "cli"
    assert main(
        ["build-dcs-demo", "--run-dir", str(run_dir), "--out", str(cli_out)]
    ) == 0
    assert (cli_out / "operator-console.html").is_file()
    assert (cli_out / "manifest.json").is_file()
