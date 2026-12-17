"""Offline consistency verification for pump-incident demo artifacts.

The verifier performs no network calls and does not use simulator ground truth
to decide whether recovery occurred.  It checks the package's internal hashes,
typed contracts, evidence lineage, authority boundary, and observed readback.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from ..integrations.contracts import (
    AuthorityDecision,
    AuthorityDecisionValue,
    EvidenceClass,
    ExecutionReceipt,
    ExecutionStatus,
    InterventionProposal,
    Observation,
    TypedAssetCatalog,
)
from .pump_incident import PumpIncidentConfig

BASE_ARTIFACTS = frozenset(
    {
        "evaluation/ground_truth.parquet",
        "evaluation/scenario-config.json",
        "inspection-proposal.json",
        "observations.jsonl",
        "switchover-proposal.json",
        "typed-asset-catalog.json",
    }
)
APPROVED_ARTIFACTS = BASE_ARTIFACTS | {
    "authority-decision.json",
    "execution-receipt.json",
}
HIDDEN_TRUTH_FIELDS = frozenset({"bearing_wear", "seal_damage", "cavitation"})


class PumpDemoVerificationReport(BaseModel):
    """Deterministic report of internal demo-package consistency."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["pump_demo_verification_report"] = "pump_demo_verification_report"
    schema_version: Literal[1] = 1
    status: Literal["valid", "invalid"]
    mode: Literal["proposal_only", "approved", "unknown"]
    terminal_state: str | None = None
    summary_digest: str | None = None
    artifact_count: int = Field(ge=0)
    observation_count: int = Field(ge=0)
    checks: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    limitation: Literal[
        "internal consistency only; summary digest requires an external trust anchor"
    ] = "internal consistency only; summary digest requires an external trust anchor"


def _sha256(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path.name}")
    return value


def _artifact_path(run_dir: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"artifact path escapes run directory: {relative}")
    resolved_root = run_dir.resolve()
    resolved = (run_dir / candidate).resolve()
    if not resolved.is_relative_to(resolved_root):
        raise ValueError(f"artifact path escapes run directory: {relative}")
    return resolved


def _read_observations(path: Path) -> tuple[Observation, ...]:
    observations: list[Observation] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            observations.append(Observation.model_validate_json(line))
        except Exception as exc:
            raise ValueError(f"invalid observation at line {line_number}: {exc}") from exc
    return tuple(observations)


def _operation_exists(catalog: TypedAssetCatalog, proposal: InterventionProposal) -> bool:
    return any(
        interface.resource_id == proposal.resource_id
        and any(
            operation.operation_id == proposal.operation_id
            for operation in interface.operations
        )
        for interface in catalog.interfaces
    )


def verify_pump_demo(run_dir: str | Path) -> PumpDemoVerificationReport:
    """Verify one proposal-only or approved pump-demo artifact directory."""

    root = Path(run_dir)
    errors: list[str] = []
    checks: list[str] = []
    summary: dict[str, Any] = {}
    summary_digest: str | None = None
    observations: tuple[Observation, ...] = ()
    artifact_count = 0

    summary_path = root / "summary.json"
    if not summary_path.is_file():
        errors.append("missing summary.json")
        return PumpDemoVerificationReport(
            status="invalid",
            mode="unknown",
            artifact_count=0,
            observation_count=0,
            checks=tuple(checks),
            errors=tuple(errors),
        )
    try:
        summary = _load_json(summary_path)
        summary_digest = _sha256(summary_path)
        checks.append("summary JSON parsed")
    except Exception as exc:
        errors.append(str(exc))

    decision_path = root / "authority-decision.json"
    receipt_path = root / "execution-receipt.json"
    if decision_path.is_file() and receipt_path.is_file():
        mode: Literal["proposal_only", "approved", "unknown"] = "approved"
    elif not decision_path.exists() and not receipt_path.exists():
        mode = "proposal_only"
    else:
        mode = "unknown"
        errors.append(
            "authority decision and execution receipt must either both exist or both be absent"
        )

    raw_hashes = summary.get("artifact_hashes", {})
    if not isinstance(raw_hashes, dict):
        errors.append("summary artifact_hashes must be an object")
        raw_hashes = {}
    artifact_count = len(raw_hashes)
    expected_artifacts = APPROVED_ARTIFACTS if mode == "approved" else BASE_ARTIFACTS
    manifest_valid = True
    if mode != "unknown" and set(raw_hashes) != expected_artifacts:
        manifest_valid = False
        errors.append(
            "artifact manifest does not match mode: "
            f"expected {sorted(expected_artifacts)}, got {sorted(raw_hashes)}"
        )
    for relative, expected_digest in sorted(raw_hashes.items()):
        try:
            artifact = _artifact_path(root, str(relative))
            if not artifact.is_file():
                manifest_valid = False
                errors.append(f"missing artifact: {relative}")
                continue
            actual_digest = _sha256(artifact)
            if actual_digest != expected_digest:
                manifest_valid = False
                errors.append(
                    f"artifact digest mismatch for {relative}: "
                    f"expected {expected_digest}, got {actual_digest}"
                )
        except Exception as exc:
            manifest_valid = False
            errors.append(str(exc))
    if raw_hashes and manifest_valid:
        checks.append("artifact paths and SHA-256 digests verified")

    config: PumpIncidentConfig | None = None
    try:
        config = PumpIncidentConfig.model_validate(
            _load_json(root / "evaluation" / "scenario-config.json")
        )
        if summary.get("scenario") != config.name:
            errors.append("summary scenario does not match evaluation scenario config")
        checks.append("evaluation scenario config parsed")
    except Exception as exc:
        errors.append(f"invalid evaluation scenario config: {exc}")

    catalog: TypedAssetCatalog | None = None
    inspection: InterventionProposal | None = None
    switchover: InterventionProposal | None = None
    try:
        catalog = TypedAssetCatalog.model_validate(
            _load_json(root / "typed-asset-catalog.json")
        )
        if catalog.interface_count != 3:
            errors.append("pump demo catalog must contain P-101, P-102, and the pump train")
        checks.append("typed asset catalog parsed")
    except Exception as exc:
        errors.append(f"invalid typed asset catalog: {exc}")
    try:
        inspection = InterventionProposal.model_validate(
            _load_json(root / "inspection-proposal.json")
        )
        switchover = InterventionProposal.model_validate(
            _load_json(root / "switchover-proposal.json")
        )
        checks.append("inspection and switchover proposals parsed")
    except Exception as exc:
        errors.append(f"invalid proposal artifact: {exc}")

    observation_path = root / "observations.jsonl"
    try:
        observation_text = observation_path.read_text(encoding="utf-8")
        leaked = sorted(field for field in HIDDEN_TRUTH_FIELDS if field in observation_text)
        if leaked:
            errors.append(f"operational observations expose hidden truth fields: {leaked}")
        observations = _read_observations(observation_path)
        ids = [observation.observation_id for observation in observations]
        if len(ids) != len(set(ids)):
            errors.append("observation IDs must be unique")
        if summary.get("observation_count") != len(observations):
            errors.append("summary observation_count does not match observations.jsonl")
        checks.append("operational observations parsed with truth-separation check")
    except Exception as exc:
        errors.append(f"invalid observations artifact: {exc}")

    observation_by_id = {
        observation.observation_id: observation for observation in observations
    }
    for name, proposal in (("inspection", inspection), ("switchover", switchover)):
        if proposal is None:
            continue
        if not proposal.evidence_refs:
            errors.append(f"{name} proposal has no evidence references")
        missing = sorted(set(proposal.evidence_refs) - set(observation_by_id))
        if missing:
            errors.append(f"{name} proposal references missing observations: {missing}")
        if catalog is not None and not _operation_exists(catalog, proposal):
            errors.append(f"{name} proposal operation is not present in the typed catalog")
    if switchover is not None and catalog is not None:
        switch_operation = next(
            (
                operation
                for interface in catalog.interfaces
                if interface.resource_id == switchover.resource_id
                for operation in interface.operations
                if operation.operation_id == switchover.operation_id
            ),
            None,
        )
        if switch_operation is None or switch_operation.execution_class != "approval_required":
            errors.append("switchover operation must be approval-required")
    if inspection is not None and switchover is not None and catalog is not None:
        checks.append("proposal operations and evidence references verified")

    truth_path = root / "evaluation" / "ground_truth.parquet"
    try:
        truth = pd.read_parquet(truth_path)
        missing_truth_columns = HIDDEN_TRUTH_FIELDS - set(truth.columns)
        if missing_truth_columns:
            errors.append(
                f"evaluation truth is missing condition fields: {sorted(missing_truth_columns)}"
            )
        if summary.get("ground_truth_row_count") != len(truth):
            errors.append("summary ground_truth_row_count does not match evaluation artifact")
        checks.append("evaluation-only ground truth parsed")
    except Exception as exc:
        errors.append(f"invalid evaluation ground truth: {exc}")

    if summary.get("network_writes") != 0:
        errors.append("pump demo must report zero network writes")
    if summary.get("p101_condition_repaired") is not False:
        errors.append("demo must not claim that P-101 condition was repaired")

    if mode == "proposal_only":
        if summary.get("terminal_state") != "awaiting_authority_decision":
            errors.append("proposal-only package must be awaiting authority decision")
        if summary.get("active_pumps_final") != ["P-101"]:
            errors.append("proposal-only package must leave P-101 active")
        for field in ("execution_time_s", "readback_time_s", "recovery_observed"):
            if summary.get(field) is not None:
                errors.append(f"proposal-only package must leave {field} unset")
        checks.append("proposal-only authority boundary checked")

    if mode == "approved":
        decision: AuthorityDecision | None = None
        receipt: ExecutionReceipt | None = None
        try:
            decision = AuthorityDecision.model_validate(_load_json(decision_path))
            receipt = ExecutionReceipt.model_validate(_load_json(receipt_path))
            checks.append("authority decision and execution receipt parsed")
        except Exception as exc:
            errors.append(f"invalid authority or receipt artifact: {exc}")
        if switchover is not None and decision is not None and receipt is not None:
            if decision.proposal_id != switchover.proposal_id:
                errors.append("authority decision does not match switchover proposal")
            if receipt.proposal_id != switchover.proposal_id:
                errors.append("execution receipt does not match switchover proposal")
            if decision.decision != AuthorityDecisionValue.ALLOW.value:
                errors.append("approved package authority decision is not allow")
            if decision.actor_role not in switchover.required_approvals:
                errors.append("authority actor role is not required by switchover proposal")
            if not (switchover.created_at <= decision.decided_at <= switchover.expires_at):
                errors.append("authority decision is outside proposal validity window")
            if receipt.status != ExecutionStatus.SUCCEEDED.value:
                errors.append("approved package execution receipt is not succeeded")
            if receipt.readback_observation_id is None:
                errors.append("execution receipt has no readback observation")
            else:
                readback = observation_by_id.get(receipt.readback_observation_id)
                if readback is None:
                    errors.append("execution receipt references missing readback observation")
                else:
                    _verify_readback(
                        readback,
                        observation_by_id,
                        receipt,
                        config,
                        errors,
                    )
                    checks.append("independent post-action readback lineage checked")
        if summary.get("terminal_state") != "recovery_observed":
            errors.append("approved package terminal state is not recovery_observed")
        if summary.get("active_pumps_final") != ["P-102"]:
            errors.append("approved package must leave only P-102 active")
        if summary.get("recovery_observed") is not True:
            errors.append("approved package summary does not report observed recovery")
        execution_time = summary.get("execution_time_s")
        readback_time = summary.get("readback_time_s")
        if not isinstance(execution_time, (int, float)) or not isinstance(
            readback_time, (int, float)
        ) or readback_time <= execution_time:
            errors.append("readback time must be later than execution time")

    return PumpDemoVerificationReport(
        status="invalid" if errors else "valid",
        mode=mode,
        terminal_state=summary.get("terminal_state"),
        summary_digest=summary_digest,
        artifact_count=artifact_count,
        observation_count=len(observations),
        checks=tuple(checks),
        errors=tuple(errors),
    )


def _verify_readback(
    readback: Observation,
    observation_by_id: dict[str, Observation],
    receipt: ExecutionReceipt,
    config: PumpIncidentConfig | None,
    errors: list[str],
) -> None:
    if readback.signal_class != "intervention-readback":
        errors.append("receipt readback has the wrong signal class")
    if readback.provenance.evidence_class != EvidenceClass.DERIVED.value:
        errors.append("receipt readback must be a derived aggregate")
    if receipt.completed_at is not None and readback.observed_at <= receipt.completed_at:
        errors.append("receipt readback must occur after execution completion")
    supporting_ids = tuple(filter(None, readback.input_ref.split(",")))
    supporting = [observation_by_id.get(identifier) for identifier in supporting_ids]
    measurements: dict[str, float] = {}
    if (
        len(supporting_ids) != 5
        or len(set(supporting_ids)) != 5
        or any(item is None for item in supporting)
    ):
        errors.append("readback aggregate must reference five supporting observations")
    else:
        typed_supporting = [item for item in supporting if item is not None]
        if any(
            item.provenance.evidence_class != EvidenceClass.OBSERVED.value
            for item in typed_supporting
        ):
            errors.append("readback inputs must be observed evidence")
        if any(
            not item.provenance.source_ref.endswith(
                "pump-station-readback-1.telemetry.batch"
            )
            for item in typed_supporting
        ):
            errors.append("readback inputs must come from the independent readback source")
        if any(item.observed_at != readback.observed_at for item in typed_supporting):
            errors.append("readback inputs and aggregate must share an observation time")
        for item in typed_supporting:
            if not isinstance(item.value, dict):
                errors.append("readback input value must be a typed measurement object")
                continue
            measurement = item.value.get("measurement")
            measured_value = item.value.get("value")
            if not isinstance(measurement, str) or not isinstance(
                measured_value, (int, float)
            ):
                errors.append("readback input must contain a numeric named measurement")
                continue
            measurements[measurement] = float(measured_value)
        expected_measurements = {
            "P101.RUN.STATUS.01",
            "P102.RUN.STATUS.01",
            "P102.DISCHARGE.P.01",
            "P102.VIBRATION.RMS.01",
            "TRAIN.PROCESS.FLOW.01",
        }
        if set(measurements) != expected_measurements:
            errors.append("readback inputs do not contain the required measurement set")
    if not isinstance(readback.value, dict):
        errors.append("readback aggregate value must be a typed object")
        return
    value = readback.value
    required = {
        "recovery_observed",
        "p101_running",
        "p102_running",
        "process_flow_kg_s",
        "min_process_flow_kg_s",
        "p102_discharge_pressure_kpa",
        "min_discharge_pressure_kpa",
        "p102_vibration_rms_mm_s",
        "max_vibration_rms_mm_s",
    }
    if not required.issubset(value):
        errors.append(f"readback aggregate is missing metrics: {sorted(required - set(value))}")
        return
    try:
        process_flow = float(value["process_flow_kg_s"])
        min_process_flow = float(value["min_process_flow_kg_s"])
        pressure = float(value["p102_discharge_pressure_kpa"])
        min_pressure = float(value["min_discharge_pressure_kpa"])
        vibration = float(value["p102_vibration_rms_mm_s"])
        max_vibration = float(value["max_vibration_rms_mm_s"])
    except (TypeError, ValueError) as exc:
        errors.append(f"readback aggregate metrics must be numeric: {exc}")
        return
    if value["recovery_observed"] is not True:
        errors.append("readback aggregate does not report recovery")
    if value["p101_running"] is not False or value["p102_running"] is not True:
        errors.append("readback aggregate does not show P-102 as sole duty pump")
    if process_flow < min_process_flow:
        errors.append("readback process flow is below recovery threshold")
    if pressure < min_pressure:
        errors.append("readback discharge pressure is below recovery threshold")
    if vibration > max_vibration:
        errors.append("readback vibration exceeds recovery threshold")
    if config is not None:
        if min_process_flow != config.nominal_flow_kg_s * config.recovery.min_flow_fraction:
            errors.append("readback flow threshold does not match scenario config")
        if min_pressure != config.recovery.min_discharge_pressure_kpa:
            errors.append("readback pressure threshold does not match scenario config")
        if max_vibration != config.recovery.max_vibration_rms_mm_s:
            errors.append("readback vibration threshold does not match scenario config")
    if measurements:
        if process_flow != measurements.get("TRAIN.PROCESS.FLOW.01"):
            errors.append("readback aggregate flow does not match observed input")
        if pressure != measurements.get("P102.DISCHARGE.P.01"):
            errors.append("readback aggregate pressure does not match observed input")
        if vibration != measurements.get("P102.VIBRATION.RMS.01"):
            errors.append("readback aggregate vibration does not match observed input")
        p101_running = measurements.get("P101.RUN.STATUS.01", 0.0) > 0.5
        p102_running = measurements.get("P102.RUN.STATUS.01", 0.0) > 0.5
        if value["p101_running"] is not p101_running:
            errors.append("readback aggregate P-101 state does not match observed input")
        if value["p102_running"] is not p102_running:
            errors.append("readback aggregate P-102 state does not match observed input")


def write_verification_report(path: str | Path, report: PumpDemoVerificationReport) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
