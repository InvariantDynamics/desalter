"""Offline verification tests for pump-demo artifact packages."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from refinery_sim.demos.pump_incident import load_pump_incident_config, run_pump_incident
from refinery_sim.demos.verification import verify_pump_demo
from refinery_sim.integrations.contracts import AuthorityDecision, AuthorityDecisionValue

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "refinery_sim" / "scenarios" / "pump_incident.yaml"


def approve(proposal):
    return AuthorityDecision(
        proposal_id=proposal.proposal_id,
        decision=AuthorityDecisionValue.ALLOW,
        actor_id="simulated-supervisor-1",
        actor_role="refinery-shift-supervisor",
        reasons=("verification test",),
        decided_at=proposal.created_at + timedelta(seconds=1),
    )


@pytest.mark.parametrize("approved", [False, True])
def test_verifier_accepts_both_governed_terminal_modes(
    tmp_path: Path,
    approved: bool,
) -> None:
    run_pump_incident(
        load_pump_incident_config(SCENARIO),
        tmp_path,
        authorizer=approve if approved else None,
    )
    first = verify_pump_demo(tmp_path)
    second = verify_pump_demo(tmp_path)
    assert first == second
    assert first.status == "valid"
    assert first.mode == ("approved" if approved else "proposal_only")
    assert not first.errors


def test_verifier_detects_digest_mismatch_and_hidden_truth_leak(tmp_path: Path) -> None:
    result = run_pump_incident(load_pump_incident_config(SCENARIO), tmp_path)
    path = result.files["observations"]
    lines = path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["value"]["measurement"] = "bearing_wear"
    lines[0] = json.dumps(first, separators=(",", ":"), sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = verify_pump_demo(tmp_path)
    assert report.status == "invalid"
    assert any("artifact digest mismatch" in error for error in report.errors)
    assert any("hidden truth fields" in error for error in report.errors)


def test_verifier_rejects_semantically_broken_readback_with_valid_file_hash(
    tmp_path: Path,
) -> None:
    result = run_pump_incident(
        load_pump_incident_config(SCENARIO),
        tmp_path,
        authorizer=approve,
    )
    receipt_path = result.files["receipt"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["readback_observation_id"] = "observation-missing-from-package"
    receipt_path.write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    receipt_digest = f"sha256:{hashlib.sha256(receipt_path.read_bytes()).hexdigest()}"
    summary_path = result.files["summary"]
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["artifact_hashes"]["execution-receipt.json"] = receipt_digest
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    report = verify_pump_demo(tmp_path)
    assert report.status == "invalid"
    assert not any("artifact digest mismatch" in error for error in report.errors)
    assert any("missing readback observation" in error for error in report.errors)


def test_verifier_rejects_manifest_path_escape(tmp_path: Path) -> None:
    result = run_pump_incident(load_pump_incident_config(SCENARIO), tmp_path)
    summary_path = result.files["summary"]
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    digest = summary["artifact_hashes"].pop("inspection-proposal.json")
    summary["artifact_hashes"]["../inspection-proposal.json"] = digest
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    report = verify_pump_demo(tmp_path)
    assert report.status == "invalid"
    assert any("artifact path escapes" in error for error in report.errors)


def test_proposal_rerun_removes_stale_approved_artifacts(tmp_path: Path) -> None:
    config = load_pump_incident_config(SCENARIO)
    run_pump_incident(config, tmp_path, authorizer=approve)
    assert (tmp_path / "authority-decision.json").is_file()
    assert (tmp_path / "execution-receipt.json").is_file()

    run_pump_incident(config, tmp_path)
    report = verify_pump_demo(tmp_path)
    assert report.status == "valid"
    assert report.mode == "proposal_only"
    assert not (tmp_path / "authority-decision.json").exists()
    assert not (tmp_path / "execution-receipt.json").exists()
