"""Closed-loop P-101 degradation and governed P-102 switchover demo.

This module performs no network calls and cannot control real equipment.  Its
executor accepts only the local ``simulation`` interface and fails closed on
missing evidence, authority, expiry, or invalid pump state.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, Field, model_validator

from ..core.stream import Stream
from ..integrations.adapters import (
    build_derived_observation,
    build_horizon_observation,
    build_observer_handoff,
    build_sensor_envelope,
    build_simulation_catalog,
    propose_operation,
)
from ..integrations.contracts import (
    AuthorityDecision,
    AuthorityDecisionValue,
    ExecutionReceipt,
    ExecutionStatus,
    InterventionProposal,
    Observation,
    TypedAssetInterface,
)
from ..units.pump_train import DutyStandbyPumpTrain

Authorizer = Callable[[InterventionProposal], AuthorityDecision]


class DetectionConfig(BaseModel):
    bearing_temperature_k: float = Field(gt=0)
    vibration_rms_mm_s: float = Field(gt=0)
    consecutive_samples: int = Field(ge=1)


class InspectionConfig(BaseModel):
    delay_s: float = Field(ge=0)
    min_thermal_delta_k: float = Field(ge=0)
    min_abnormal_motion_score: float = Field(ge=0, le=1)


class RecoveryConfig(BaseModel):
    observation_delay_s: float = Field(gt=0)
    min_flow_fraction: float = Field(gt=0, le=1)
    min_discharge_pressure_kpa: float = Field(gt=0)
    max_vibration_rms_mm_s: float = Field(gt=0)


class PumpIncidentConfig(BaseModel):
    name: str = "p101-bearing-degradation"
    seed: int = 4101
    start_at: datetime = datetime(2026, 8, 5, 18, 0, tzinfo=UTC)
    duration_s: float = Field(gt=0)
    dt: float = Field(gt=0)
    sample_every_s: float = Field(gt=0)
    degradation_start_s: float = Field(ge=0)
    proposal_ttl_s: float = Field(gt=0)
    nominal_flow_kg_s: float = Field(gt=0)
    feed_temperature_k: float = Field(gt=0)
    feed_pressure_kpa: float = Field(gt=0)
    pump_train: dict[str, Any] = Field(default_factory=dict)
    detection: DetectionConfig
    inspection: InspectionConfig
    recovery: RecoveryConfig

    @model_validator(mode="after")
    def require_step_alignment(self) -> PumpIncidentConfig:
        ratio = self.sample_every_s / self.dt
        if abs(ratio - round(ratio)) > 1e-9:
            raise ValueError("sample_every_s must be an integer multiple of dt")
        if self.degradation_start_s >= self.duration_s:
            raise ValueError("degradation must begin before scenario end")
        return self


@dataclass
class PumpIncidentResult:
    out_dir: Path
    files: dict[str, Path]
    summary: dict[str, Any]
    observations: tuple[Observation, ...]
    inspection_proposal: InterventionProposal | None
    switchover_proposal: InterventionProposal | None
    decision: AuthorityDecision | None
    receipt: ExecutionReceipt | None


class _PumpDemoWorld:
    def __init__(self, train: DutyStandbyPumpTrain):
        self.units = {
            "P-101": train.asset_view("P-101"),
            "P-102": train.asset_view("P-102"),
            train.name: train,
        }


class SimulatorPumpExecutor:
    """Fail-closed executor scoped to one local pump-train interface."""

    def __init__(self, train: DutyStandbyPumpTrain, interface: TypedAssetInterface):
        self.train = train
        self.interface = interface
        self._receipts: dict[str, tuple[str, ExecutionReceipt]] = {}

    def _reject(
        self,
        proposal: InterventionProposal,
        idempotency_key: str,
        accepted_at: datetime,
        error: str,
    ) -> ExecutionReceipt:
        return ExecutionReceipt(
            proposal_id=proposal.proposal_id,
            idempotency_key=idempotency_key,
            status=ExecutionStatus.REJECTED,
            accepted_at=accepted_at,
            completed_at=accepted_at,
            error=error,
        )

    def execute(
        self,
        *,
        proposal: InterventionProposal,
        decision: AuthorityDecision,
        idempotency_key: str,
        accepted_at: datetime,
    ) -> ExecutionReceipt:
        prior = self._receipts.get(idempotency_key)
        if prior is not None:
            prior_proposal_id, prior_receipt = prior
            if prior_proposal_id == proposal.proposal_id:
                return prior_receipt
            return self._reject(
                proposal,
                idempotency_key,
                accepted_at,
                "idempotency key is already bound to another proposal",
            )

        expected_operation = f"{self.interface.resource_id}.switch-to-p102"
        operation = next(
            (
                item
                for item in self.interface.operations
                if item.operation_id == expected_operation
            ),
            None,
        )
        errors: list[str] = []
        if self.interface.environment != "simulation" or self.interface.provider != "refinery_sim":
            errors.append("executor accepts only a refinery_sim simulation interface")
        if operation is None or operation.execution_class != "approval_required":
            errors.append("interface does not expose the approval-required atomic switchover")
        if proposal.resource_id != self.interface.resource_id:
            errors.append("proposal resource does not match pump train")
        if proposal.operation_id != expected_operation:
            errors.append("proposal operation does not match atomic switchover")
        if not proposal.evidence_refs:
            errors.append("switchover proposal requires evidence references")
        if proposal.parameters.get("from_asset_id") != "P-101":
            errors.append("switchover source must be P-101")
        if proposal.parameters.get("target_asset_id") != "P-102":
            errors.append("switchover target must be P-102")
        if decision.proposal_id != proposal.proposal_id:
            errors.append("authority decision does not match proposal")
        if decision.decision != AuthorityDecisionValue.ALLOW.value:
            errors.append("authority decision did not allow execution")
        if decision.actor_role not in proposal.required_approvals:
            errors.append("authority role is not one of the required approvals")
        if not (proposal.created_at <= decision.decided_at <= proposal.expires_at):
            errors.append("authority decision is outside the proposal validity window")
        if accepted_at < decision.decided_at or accepted_at > proposal.expires_at:
            errors.append("execution acceptance is outside the approved validity window")
        if not self.train.pumps["P-101"].running:
            errors.append("P-101 is not the active duty pump")
        if self.train.pumps["P-102"].running or not self.train.pumps["P-102"].available:
            errors.append("P-102 is not available standby")
        if errors:
            return self._reject(proposal, idempotency_key, accepted_at, "; ".join(errors))

        self.train.apply_simulator_switchover("P-102")
        receipt = ExecutionReceipt(
            proposal_id=proposal.proposal_id,
            idempotency_key=idempotency_key,
            status=ExecutionStatus.SUCCEEDED,
            accepted_at=accepted_at,
            completed_at=accepted_at,
        )
        self._receipts[idempotency_key] = (proposal.proposal_id, receipt)
        return receipt

    def attach_readback(
        self,
        *,
        receipt: ExecutionReceipt,
        observation_id: str,
    ) -> ExecutionReceipt:
        updated = receipt.model_copy(update={"readback_observation_id": observation_id})
        self._receipts[receipt.idempotency_key] = (receipt.proposal_id, updated)
        return updated


def load_pump_incident_config(path: str | Path) -> PumpIncidentConfig:
    with Path(path).open(encoding="utf-8") as handle:
        return PumpIncidentConfig.model_validate(yaml.safe_load(handle) or {})


def _json_bytes(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return (
        json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json_bytes(value))


def _sha256(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _signal_class(tag: str) -> str:
    if ".T." in tag:
        return "temperature"
    if ".P." in tag:
        return "pressure"
    if "VIBRATION" in tag:
        return "vibration"
    if "FLOW" in tag:
        return "flow"
    if "EFFICIENCY" in tag:
        return "efficiency"
    return "status"


def _append_operational_observations(
    *,
    observations: list[Observation],
    readings: dict[str, float],
    sequence: int,
    observed_at: datetime,
) -> dict[str, Observation]:
    emitted: dict[str, Observation] = {}
    grouped = {
        "P-101": {
            tag.removeprefix("P-101."): value
            for tag, value in readings.items()
            if tag.startswith("P-101.")
        },
        "P-102": {
            tag.removeprefix("P-102."): value
            for tag, value in readings.items()
            if tag.startswith("P-102.")
        },
        "PUMP-TRAIN-01": {
            tag: value for tag, value in readings.items() if tag.startswith("TRAIN.")
        },
    }
    for asset_id, asset_readings in grouped.items():
        envelope = build_sensor_envelope(
            tenant_id="resonance",
            environment_id="pump-demo",
            sensor_id=f"{asset_id.lower()}-operational-1",
            sequence=sequence,
            observed_at=observed_at,
            readings=asset_readings,
            scope=asset_id,
            labels={"asset_id": asset_id, "source": "simulated-operational-sensor"},
        )
        handoff = build_observer_handoff(envelope)
        for telemetry in handoff.envelope.telemetry_batch.observations:
            observation = build_horizon_observation(
                handoff=handoff,
                telemetry=telemetry,
                world_id="refinery-pump-demo",
                resource_id=f"asset://refinery/{asset_id.lower()}",
                signal_class=_signal_class(telemetry.name),
                confidence=0.93,
            )
            observations.append(observation)
            emitted[f"{asset_id}.{telemetry.name}"] = observation
    return emitted


def _inspection_observations(
    *,
    train: DutyStandbyPumpTrain,
    rng: np.random.Generator,
    sequence: int,
    observed_at: datetime,
) -> tuple[list[Observation], dict[str, float]]:
    # A separate synthetic observer measures physical effects.  Values are
    # noisy evidence, not copies of hidden wear/seal/cavitation state.
    p101 = train.pumps["P-101"]
    readings = {
        "THERMAL.DELTA.T.01": max(
            0.0,
            p101.bearing_temperature_k
            - train.ambient_temperature_k
            + float(rng.normal(0.0, 0.8)),
        ),
        "ABNORMAL.MOTION.SCORE.01": max(
            0.0,
            min(1.0, (p101.vibration_rms_mm_s - 1.0) / 7.0 + float(rng.normal(0.0, 0.02))),
        ),
        "VISIBLE.LEAK.SCORE.01": max(
            0.0,
            min(1.0, p101.leak_flow_kg_s * 15.0 + float(rng.normal(0.0, 0.02))),
        ),
    }
    envelope = build_sensor_envelope(
        tenant_id="resonance",
        environment_id="pump-demo",
        sensor_id="quest-inspection-1",
        sequence=sequence,
        observed_at=observed_at,
        readings=readings,
        scope="P-101",
        labels={"asset_id": "P-101", "source": "simulated-independent-inspection"},
    )
    handoff = build_observer_handoff(envelope)
    emitted = [
        build_horizon_observation(
            handoff=handoff,
            telemetry=telemetry,
            world_id="refinery-pump-demo",
            resource_id="asset://refinery/p-101",
            signal_class=_signal_class(telemetry.name),
            confidence=0.90,
        )
        for telemetry in handoff.envelope.telemetry_batch.observations
    ]
    return emitted, readings


def _readback_observations(
    *,
    readings: dict[str, float],
    sequence: int,
    observed_at: datetime,
    recovered: bool,
    config: PumpIncidentConfig,
) -> tuple[list[Observation], Observation]:
    readback_readings = {
        "P101.RUN.STATUS.01": readings["P-101.RUN.STATUS.01"],
        "P102.RUN.STATUS.01": readings["P-102.RUN.STATUS.01"],
        "P102.DISCHARGE.P.01": readings["P-102.DISCHARGE.P.01"],
        "P102.VIBRATION.RMS.01": readings["P-102.VIBRATION.RMS.01"],
        "TRAIN.PROCESS.FLOW.01": readings["TRAIN.PROCESS.FLOW.01"],
    }
    envelope = build_sensor_envelope(
        tenant_id="resonance",
        environment_id="pump-demo",
        sensor_id="pump-station-readback-1",
        sequence=sequence,
        observed_at=observed_at,
        readings=readback_readings,
        scope="PUMP-TRAIN-01",
        labels={
            "source": "simulated-independent-readback",
            "readback_kind": "post-intervention",
        },
    )
    handoff = build_observer_handoff(envelope)
    supporting = [
        build_horizon_observation(
            handoff=handoff,
            telemetry=telemetry,
            world_id="refinery-pump-demo",
            resource_id="asset://refinery/pump-train-01",
            signal_class=_signal_class(telemetry.name),
            confidence=0.95,
        )
        for telemetry in handoff.envelope.telemetry_batch.observations
    ]
    aggregate = build_derived_observation(
        tenant_id="resonance",
        environment_id="pump-demo",
        scope="PUMP-TRAIN-01",
        signal_class="intervention-readback",
        world_id="refinery-pump-demo",
        resource_id="asset://refinery/pump-train-01",
        observed_at=observed_at,
        value={
            "recovery_observed": recovered,
            "p101_running": readings["P-101.RUN.STATUS.01"] > 0.5,
            "p102_running": readings["P-102.RUN.STATUS.01"] > 0.5,
            "process_flow_kg_s": readings["TRAIN.PROCESS.FLOW.01"],
            "min_process_flow_kg_s": (
                config.nominal_flow_kg_s * config.recovery.min_flow_fraction
            ),
            "p102_discharge_pressure_kpa": readings["P-102.DISCHARGE.P.01"],
            "min_discharge_pressure_kpa": config.recovery.min_discharge_pressure_kpa,
            "p102_vibration_rms_mm_s": readings["P-102.VIBRATION.RMS.01"],
            "max_vibration_rms_mm_s": config.recovery.max_vibration_rms_mm_s,
        },
        confidence=0.95,
        source_ref="refinery_sim://post-intervention-readback",
        input_refs=(observation.observation_id for observation in supporting),
    )
    return supporting, aggregate


def run_pump_incident(
    config: PumpIncidentConfig,
    out_dir: str | Path,
    *,
    authorizer: Authorizer | None = None,
) -> PumpIncidentResult:
    """Run the deterministic demo; default behavior stops at proposal."""

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    evaluation_dir = out / "evaluation"
    evaluation_dir.mkdir(parents=True, exist_ok=True)

    train_params = dict(config.pump_train)
    train_params.update(
        {"seed": config.seed, "rated_flow_kg_s": config.nominal_flow_kg_s}
    )
    train = DutyStandbyPumpTrain("PUMP-TRAIN-01", train_params)
    feed = Stream(
        flow=config.nominal_flow_kg_s,
        T=config.feed_temperature_k,
        P=config.feed_pressure_kpa,
        comp={"NAPHTHA": 1.0},
    )
    train.register_io(
        {"feed": feed},
        {port: Stream() for port in DutyStandbyPumpTrain.PORTS},
    )
    catalog = build_simulation_catalog(
        _PumpDemoWorld(train),
        world_id="refinery-pump-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=config.start_at,
    )
    interfaces = {interface.resource_id: interface for interface in catalog.interfaces}
    p101_interface = interfaces["asset://refinery/p-101"]
    train_interface = interfaces["asset://refinery/pump-train-01"]
    executor = SimulatorPumpExecutor(train, train_interface)
    inspection_rng = np.random.default_rng(config.seed + 10_000)

    observations: list[Observation] = []
    truth_records: list[dict[str, Any]] = []
    inspection_proposal: InterventionProposal | None = None
    switchover_proposal: InterventionProposal | None = None
    decision: AuthorityDecision | None = None
    receipt: ExecutionReceipt | None = None
    anomaly_observation: Observation | None = None
    readback: Observation | None = None
    detection_time_s: float | None = None
    inspection_time_s: float | None = None
    execution_time_s: float | None = None
    readback_time_s: float | None = None
    recovery_passed: bool | None = None
    consecutive = 0
    latest_emitted: dict[str, Observation] = {}
    latest_readings: dict[str, float] = {}
    sample_steps = int(round(config.sample_every_s / config.dt))
    total_steps = int(round(config.duration_s / config.dt))

    for index in range(total_steps):
        t_before = index * config.dt
        if t_before >= config.degradation_start_s:
            train.set_degradation_active(True)
        train.step(config.dt, t_before)
        time_s = (index + 1) * config.dt
        if (index + 1) % sample_steps != 0 and index != total_steps - 1:
            continue

        truth_records.extend(train.ground_truth_records(time_s))
        latest_readings = train.sensors()
        observed_at = config.start_at + timedelta(seconds=time_s)
        latest_emitted = _append_operational_observations(
            observations=observations,
            readings=latest_readings,
            sequence=index + 1,
            observed_at=observed_at,
        )

        p101_hot = (
            latest_readings["P-101.BEARING.T.01"]
            >= config.detection.bearing_temperature_k
        )
        p101_vibrating = (
            latest_readings["P-101.VIBRATION.RMS.01"]
            >= config.detection.vibration_rms_mm_s
        )
        consecutive = consecutive + 1 if p101_hot and p101_vibrating else 0
        if anomaly_observation is None and consecutive >= config.detection.consecutive_samples:
            inputs = (
                latest_emitted["P-101.BEARING.T.01"].observation_id,
                latest_emitted["P-101.VIBRATION.RMS.01"].observation_id,
            )
            anomaly_observation = build_derived_observation(
                tenant_id="resonance",
                environment_id="pump-demo",
                scope="P-101",
                signal_class="degradation-indication",
                world_id="refinery-pump-demo",
                resource_id="asset://refinery/p-101",
                observed_at=observed_at,
                value={
                    "bearing_temperature_k": latest_readings["P-101.BEARING.T.01"],
                    "bearing_temperature_threshold_k": config.detection.bearing_temperature_k,
                    "vibration_rms_mm_s": latest_readings["P-101.VIBRATION.RMS.01"],
                    "vibration_threshold_mm_s": config.detection.vibration_rms_mm_s,
                    "consecutive_samples": consecutive,
                },
                confidence=0.88,
                source_ref="refinery_sim://condition-observer/p101",
                input_refs=inputs,
            )
            observations.append(anomaly_observation)
            detection_time_s = time_s
            inspection_operation = next(
                operation
                for operation in p101_interface.operations
                if operation.interaction_id == "request-inspection"
            )
            inspection_proposal = propose_operation(
                interface=p101_interface,
                operation_id=inspection_operation.operation_id,
                requested_by="horizon-condition-observer",
                rationale=(
                    "Corroborate sustained high temperature and vibration "
                    "with independent evidence."
                ),
                parameters={"inspection_mode": "quest-thermal-visual"},
                risk_statement="Observation only; no equipment actuation.",
                required_approvals=(),
                evidence_refs=(anomaly_observation.observation_id,),
                expected_effects=("reduce uncertainty in P-101 condition",),
                created_at=observed_at,
                ttl=timedelta(seconds=config.proposal_ttl_s),
            )

        inspection_due = (
            detection_time_s is not None
            and time_s >= detection_time_s + config.inspection.delay_s
        )
        if inspection_time_s is None and inspection_due:
            inspection_observations, inspection_readings = _inspection_observations(
                train=train,
                rng=inspection_rng,
                sequence=index + 1,
                observed_at=observed_at,
            )
            observations.extend(inspection_observations)
            inspection_time_s = time_s
            inspection_confirmed = (
                inspection_readings["THERMAL.DELTA.T.01"]
                >= config.inspection.min_thermal_delta_k
                and inspection_readings["ABNORMAL.MOTION.SCORE.01"]
                >= config.inspection.min_abnormal_motion_score
            )
            if inspection_confirmed and anomaly_observation is not None:
                switchover_operation = next(
                    operation
                    for operation in train_interface.operations
                    if operation.interaction_id == "switch-to-p102"
                )
                evidence_refs = (
                    anomaly_observation.observation_id,
                    *(observation.observation_id for observation in inspection_observations),
                )
                switchover_proposal = propose_operation(
                    interface=train_interface,
                    operation_id=switchover_operation.operation_id,
                    requested_by="refinery-assistance-agent",
                    rationale=(
                        "Independent thermal and motion evidence corroborates "
                        "degraded P-101 operation."
                    ),
                    parameters={
                        "from_asset_id": "P-101",
                        "target_asset_id": "P-102",
                        "execution_scope": "simulator_only_atomic",
                    },
                    risk_statement=(
                        "Incorrect transfer could interrupt simulated flow; "
                        "no real equipment is connected."
                    ),
                    required_approvals=("refinery-shift-supervisor",),
                    evidence_refs=evidence_refs,
                    expected_effects=(
                        "P-101 stops and P-102 becomes the sole duty pump",
                        "process flow and discharge pressure recover",
                    ),
                    created_at=observed_at,
                    ttl=timedelta(seconds=config.proposal_ttl_s),
                )
                if authorizer is not None:
                    decision = authorizer(switchover_proposal)
                    receipt = executor.execute(
                        proposal=switchover_proposal,
                        decision=decision,
                        idempotency_key=switchover_proposal.proposal_id,
                        accepted_at=decision.decided_at,
                    )
                    if receipt.status == ExecutionStatus.SUCCEEDED.value:
                        execution_time_s = time_s

        readback_due = (
            execution_time_s is not None
            and readback is None
            and time_s >= execution_time_s + config.recovery.observation_delay_s
        )
        if readback_due and receipt is not None:
            recovery_passed = bool(
                latest_readings["P-101.RUN.STATUS.01"] < 0.5
                and latest_readings["P-102.RUN.STATUS.01"] > 0.5
                and latest_readings["TRAIN.PROCESS.FLOW.01"]
                >= config.nominal_flow_kg_s * config.recovery.min_flow_fraction
                and latest_readings["P-102.DISCHARGE.P.01"]
                >= config.recovery.min_discharge_pressure_kpa
                and latest_readings["P-102.VIBRATION.RMS.01"]
                <= config.recovery.max_vibration_rms_mm_s
            )
            supporting_readback, readback = _readback_observations(
                readings=latest_readings,
                sequence=index + 1,
                observed_at=observed_at,
                recovered=recovery_passed,
                config=config,
            )
            observations.extend(supporting_readback)
            observations.append(readback)
            receipt = executor.attach_readback(
                receipt=receipt,
                observation_id=readback.observation_id,
            )
            readback_time_s = time_s

    files: dict[str, Path] = {}
    files["catalog"] = out / "typed-asset-catalog.json"
    _write_json(files["catalog"], catalog)
    files["observations"] = out / "observations.jsonl"
    files["observations"].write_bytes(
        b"".join(
            json.dumps(
                observation.model_dump(mode="json"),
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
            for observation in observations
        )
    )
    files["ground_truth"] = evaluation_dir / "ground_truth.parquet"
    pd.DataFrame(truth_records).to_parquet(files["ground_truth"], index=False)
    files["scenario_config"] = evaluation_dir / "scenario-config.json"
    _write_json(files["scenario_config"], config)
    if inspection_proposal is not None:
        files["inspection_proposal"] = out / "inspection-proposal.json"
        _write_json(files["inspection_proposal"], inspection_proposal)
    if switchover_proposal is not None:
        files["switchover_proposal"] = out / "switchover-proposal.json"
        _write_json(files["switchover_proposal"], switchover_proposal)
    if decision is not None:
        files["decision"] = out / "authority-decision.json"
        _write_json(files["decision"], decision)
    else:
        (out / "authority-decision.json").unlink(missing_ok=True)
    if receipt is not None:
        files["receipt"] = out / "execution-receipt.json"
        _write_json(files["receipt"], receipt)
    else:
        (out / "execution-receipt.json").unlink(missing_ok=True)

    if switchover_proposal is None:
        terminal_state = "inspection_not_confirmed"
    elif authorizer is None:
        terminal_state = "awaiting_authority_decision"
    elif receipt is None or receipt.status == ExecutionStatus.REJECTED.value:
        terminal_state = "execution_rejected"
    elif readback is None:
        terminal_state = "awaiting_readback"
    elif recovery_passed:
        terminal_state = "recovery_observed"
    else:
        terminal_state = "recovery_not_observed"
    summary: dict[str, Any] = {
        "scenario": config.name,
        "terminal_state": terminal_state,
        "authority_boundary": (
            "default run stops at proposal; optional approval executes only the local simulator"
        ),
        "network_writes": 0,
        "detection_time_s": detection_time_s,
        "inspection_time_s": inspection_time_s,
        "execution_time_s": execution_time_s,
        "readback_time_s": readback_time_s,
        "recovery_observed": recovery_passed,
        "observation_count": len(observations),
        "ground_truth_row_count": len(truth_records),
        "active_pumps_final": [
            asset_id for asset_id, pump in train.pumps.items() if pump.running
        ],
        "p101_condition_repaired": False,
        "artifact_hashes": {
            path.relative_to(out).as_posix(): _sha256(path)
            for path in files.values()
        },
    }
    files["summary"] = out / "summary.json"
    _write_json(files["summary"], summary)
    return PumpIncidentResult(
        out_dir=out,
        files=files,
        summary=summary,
        observations=tuple(observations),
        inspection_proposal=inspection_proposal,
        switchover_proposal=switchover_proposal,
        decision=decision,
        receipt=receipt,
    )
