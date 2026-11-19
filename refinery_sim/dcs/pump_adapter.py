"""Deterministic pump-demo observations to DCS tags, alarms, and SOE records."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from importlib.resources import files as resource_files
from pathlib import Path
from typing import Any

import pandas as pd

from ..demos.pump_incident import PumpIncidentConfig
from ..demos.verification import PumpDemoVerificationReport, verify_pump_demo
from ..integrations.contracts import (
    AuthorityDecision,
    ExecutionReceipt,
    InterventionProposal,
    Observation,
    content_hash,
    make_event_id,
)
from .alarms import AlarmEngine
from .contracts import (
    DcsAlarmCatalog,
    DcsAlarmDefinition,
    DcsAlarmDirection,
    DcsAlarmEvent,
    DcsDataType,
    DcsPackageManifest,
    DcsSequenceEvent,
    DcsSequenceKind,
    DcsTagCatalog,
    DcsTagDefinition,
    DcsTagKind,
    DcsTagQuality,
    DcsTagSample,
    DcsTagSnapshot,
    DcsWritePolicy,
)

_SEQUENCE_KIND_ORDER = {
    DcsSequenceKind.ALARM.value: 0,
    DcsSequenceKind.OBSERVATION.value: 1,
    DcsSequenceKind.PROPOSAL.value: 2,
    DcsSequenceKind.AUTHORITY.value: 3,
    DcsSequenceKind.EXECUTION.value: 4,
    DcsSequenceKind.READBACK.value: 5,
}


@dataclass
class DcsBuildResult:
    out_dir: Path
    files: dict[str, Path]
    manifest: DcsPackageManifest
    tag_catalog: DcsTagCatalog
    alarm_catalog: DcsAlarmCatalog
    snapshots: tuple[DcsTagSnapshot, ...]
    alarm_events: tuple[DcsAlarmEvent, ...]
    sequence_events: tuple[DcsSequenceEvent, ...]


def _definition(
    tag_id: str,
    asset_id: str,
    source_measurement: str,
    display_name: str,
    kind: DcsTagKind,
    data_type: DcsDataType,
    unit: str,
    expected_min: float,
    expected_max: float,
    scan_period_s: float,
    description: str,
) -> DcsTagDefinition:
    return DcsTagDefinition(
        tag_id=tag_id,
        asset_id=asset_id,
        source_measurement=source_measurement,
        display_name=display_name,
        kind=kind,
        data_type=data_type,
        engineering_unit=unit,
        expected_min=expected_min,
        expected_max=expected_max,
        scan_period_s=scan_period_s,
        write_policy=DcsWritePolicy.READ_ONLY,
        historian_enabled=True,
        description=description,
        labels={"simulated": "true", "operator_visible": "true"},
    )


def build_pump_tag_catalog(config: PumpIncidentConfig) -> DcsTagCatalog:
    scan = config.sample_every_s
    tags: list[DcsTagDefinition] = []
    for asset_id in ("P-101", "P-102"):
        compact = asset_id.replace("-", "")
        tags.extend(
            (
                _definition(
                    f"{compact}.BRG_TI_01.PV",
                    asset_id,
                    "BEARING.T.01",
                    f"{asset_id} bearing temperature",
                    DcsTagKind.PROCESS_VALUE,
                    DcsDataType.FLOAT,
                    "K",
                    250.0,
                    450.0,
                    scan,
                    "Noisy bearing-temperature process value.",
                ),
                _definition(
                    f"{compact}.BRG_VI_01.PV",
                    asset_id,
                    "VIBRATION.RMS.01",
                    f"{asset_id} bearing vibration",
                    DcsTagKind.PROCESS_VALUE,
                    DcsDataType.FLOAT,
                    "mm/s RMS",
                    0.0,
                    25.0,
                    scan,
                    "Noisy bearing-vibration process value.",
                ),
                _definition(
                    f"{compact}.DISCH_FI_01.PV",
                    asset_id,
                    "DISCHARGE.FLOW.01",
                    f"{asset_id} discharge flow",
                    DcsTagKind.PROCESS_VALUE,
                    DcsDataType.FLOAT,
                    "kg/s",
                    0.0,
                    config.nominal_flow_kg_s * 1.2,
                    scan,
                    "Noisy pump discharge-flow process value.",
                ),
                _definition(
                    f"{compact}.DISCH_PI_01.PV",
                    asset_id,
                    "DISCHARGE.P.01",
                    f"{asset_id} discharge pressure",
                    DcsTagKind.PROCESS_VALUE,
                    DcsDataType.FLOAT,
                    "kPa",
                    0.0,
                    1500.0,
                    scan,
                    "Noisy pump discharge-pressure process value.",
                ),
                _definition(
                    f"{compact}.SEAL_FI_02.PV",
                    asset_id,
                    "SEAL.LEAK.FLOW.01",
                    f"{asset_id} seal leakage",
                    DcsTagKind.PROCESS_VALUE,
                    DcsDataType.FLOAT,
                    "kg/s",
                    0.0,
                    5.0,
                    scan,
                    "Noisy seal-leak observation; not hidden seal-damage truth.",
                ),
                _definition(
                    f"{compact}.HYD_EFF_01.CALC",
                    asset_id,
                    "HYDRAULIC.EFFICIENCY.01",
                    f"{asset_id} hydraulic efficiency",
                    DcsTagKind.CALCULATED,
                    DcsDataType.FLOAT,
                    "fraction",
                    0.0,
                    1.0,
                    scan,
                    "Observed hydraulic-efficiency estimate.",
                ),
                _definition(
                    f"{compact}.RUN_STS",
                    asset_id,
                    "RUN.STATUS.01",
                    f"{asset_id} running status",
                    DcsTagKind.STATUS,
                    DcsDataType.BOOLEAN,
                    "boolean",
                    0.0,
                    1.0,
                    scan,
                    "Observed simulated pump running state.",
                ),
                _definition(
                    f"{compact}.AVAIL_STS",
                    asset_id,
                    "AVAILABLE.STATUS.01",
                    f"{asset_id} availability status",
                    DcsTagKind.STATUS,
                    DcsDataType.BOOLEAN,
                    "boolean",
                    0.0,
                    1.0,
                    scan,
                    "Observed simulated pump availability state.",
                ),
            )
        )
    tags.append(
        _definition(
            "PUMP_TRAIN_01.PROCESS_FI_01.PV",
            "PUMP-TRAIN-01",
            "TRAIN.PROCESS.FLOW.01",
            "Pump train process flow",
            DcsTagKind.PROCESS_VALUE,
            DcsDataType.FLOAT,
            "kg/s",
            0.0,
            config.nominal_flow_kg_s * 1.2,
            scan,
            "Noisy total process-flow value downstream of the pump train.",
        )
    )
    ordered = tuple(sorted(tags, key=lambda item: item.tag_id))
    core = {
        "world_id": "refinery-pump-demo",
        "environment": "simulation",
        "tags": [tag.model_dump(mode="json") for tag in ordered],
    }
    return DcsTagCatalog(
        world_id="refinery-pump-demo",
        generated_at=config.start_at,
        tag_count=len(ordered),
        content_hash=content_hash(core),
        tags=ordered,
    )


def build_pump_alarm_catalog(
    config: PumpIncidentConfig,
    generated_at: datetime,
) -> DcsAlarmCatalog:
    alarms = (
        DcsAlarmDefinition(
            alarm_id="ALM.P101.BRG_TEMP.HI",
            tag_id="P101.BRG_TI_01.PV",
            display_name="P-101 bearing temperature high",
            direction=DcsAlarmDirection.HIGH,
            threshold=config.detection.bearing_temperature_k,
            priority=2,
            deadband=2.0,
            on_delay_s=60.0,
            enabled_when_tag_id="P101.RUN_STS",
            operator_response="Confirm vibration and request an independent inspection.",
        ),
        DcsAlarmDefinition(
            alarm_id="ALM.P101.BRG_VIB.HI",
            tag_id="P101.BRG_VI_01.PV",
            display_name="P-101 bearing vibration high",
            direction=DcsAlarmDirection.HIGH,
            threshold=config.detection.vibration_rms_mm_s,
            priority=1,
            deadband=0.25,
            on_delay_s=60.0,
            enabled_when_tag_id="P101.RUN_STS",
            operator_response="Confirm temperature and request an independent inspection.",
        ),
        DcsAlarmDefinition(
            alarm_id="ALM.PUMP_TRAIN.FLOW.LO",
            tag_id="PUMP_TRAIN_01.PROCESS_FI_01.PV",
            display_name="Pump train process flow low",
            direction=DcsAlarmDirection.LOW,
            threshold=config.nominal_flow_kg_s * config.recovery.min_flow_fraction,
            priority=1,
            deadband=2.0,
            on_delay_s=30.0,
            operator_response="Verify duty-pump state and downstream process demand.",
        ),
        DcsAlarmDefinition(
            alarm_id="ALM.P102.DISCH_PRESS.LO",
            tag_id="P102.DISCH_PI_01.PV",
            display_name="P-102 discharge pressure low",
            direction=DcsAlarmDirection.LOW,
            threshold=config.recovery.min_discharge_pressure_kpa,
            priority=1,
            deadband=10.0,
            on_delay_s=30.0,
            enabled_when_tag_id="P102.RUN_STS",
            operator_response="Verify P-102 running state and process-flow recovery.",
        ),
        DcsAlarmDefinition(
            alarm_id="ALM.P102.BRG_VIB.HI",
            tag_id="P102.BRG_VI_01.PV",
            display_name="P-102 bearing vibration high",
            direction=DcsAlarmDirection.HIGH,
            threshold=config.recovery.max_vibration_rms_mm_s,
            priority=2,
            deadband=0.25,
            on_delay_s=30.0,
            enabled_when_tag_id="P102.RUN_STS",
            operator_response="Assess backup-pump condition and preserve process safety.",
        ),
    )
    core = {
        "generated_at": generated_at.isoformat(),
        "alarms": [alarm.model_dump(mode="json") for alarm in alarms],
    }
    return DcsAlarmCatalog(
        generated_at=generated_at,
        alarm_count=len(alarms),
        content_hash=content_hash(core),
        alarms=alarms,
    )


def _observation_mapping(catalog: DcsTagCatalog) -> dict[tuple[str, str], DcsTagDefinition]:
    return {
        (tag.asset_id, tag.source_measurement): tag
        for tag in catalog.tags
    }


def build_tag_snapshots(
    observations: tuple[Observation, ...],
    catalog: DcsTagCatalog,
    config: PumpIncidentConfig,
    source_summary_digest: str,
) -> tuple[DcsTagSnapshot, ...]:
    mapping = _observation_mapping(catalog)
    grouped: dict[datetime, list[tuple[DcsTagDefinition, Observation, float]]] = defaultdict(list)
    for observation in observations:
        if not observation.provenance.source_ref.endswith("-operational-1.telemetry.batch"):
            continue
        if not isinstance(observation.value, dict):
            continue
        measurement = observation.value.get("measurement")
        value = observation.value.get("value")
        if not isinstance(measurement, str) or not isinstance(value, (int, float)):
            continue
        asset_id = {
            "asset://refinery/p-101": "P-101",
            "asset://refinery/p-102": "P-102",
            "asset://refinery/pump-train-01": "PUMP-TRAIN-01",
        }.get(observation.resource_id or "")
        definition = mapping.get((asset_id or "", measurement))
        if definition is not None:
            grouped[observation.observed_at].append((definition, observation, float(value)))

    expected = {tag.tag_id for tag in catalog.tags}
    snapshots: list[DcsTagSnapshot] = []
    for sequence, observed_at in enumerate(sorted(grouped), 1):
        rows = grouped[observed_at]
        observed_tags = {definition.tag_id for definition, _, _ in rows}
        if observed_tags != expected or len(rows) != len(expected):
            missing = sorted(expected - observed_tags)
            extra = sorted(observed_tags - expected)
            raise ValueError(
                f"incoherent DCS scan at {observed_at.isoformat()}: "
                f"missing={missing}, extra={extra}, rows={len(rows)}"
            )
        sim_time_s = (observed_at - config.start_at).total_seconds()
        samples = tuple(
            DcsTagSample(
                tag_id=definition.tag_id,
                sequence=sequence,
                observed_at=observed_at,
                sim_time_s=sim_time_s,
                value=(
                    value > 0.5
                    if definition.data_type == DcsDataType.BOOLEAN.value
                    else value
                ),
                quality=DcsTagQuality.GOOD,
                source_observation_id=observation.observation_id,
            )
            for definition, observation, value in sorted(
                rows, key=lambda item: item[0].tag_id
            )
        )
        values_hash = content_hash(
            {sample.tag_id: sample.value for sample in samples}
        )
        snapshots.append(
            DcsTagSnapshot(
                snapshot_id=make_event_id(
                    "dcs-snapshot",
                    source_summary_digest,
                    sequence,
                    observed_at.isoformat(),
                    values_hash,
                ),
                sequence=sequence,
                observed_at=observed_at,
                sim_time_s=sim_time_s,
                quality=DcsTagQuality.GOOD,
                values=samples,
            )
        )
    if not snapshots:
        raise ValueError("no coherent operational observations were available for DCS scans")
    return tuple(snapshots)


def process_alarms(
    snapshots: tuple[DcsTagSnapshot, ...],
    catalog: DcsAlarmCatalog,
) -> tuple[tuple[DcsAlarmEvent, ...], tuple[dict[str, Any], ...]]:
    engine = AlarmEngine(catalog.alarms)
    events: list[DcsAlarmEvent] = []
    history: list[dict[str, Any]] = []
    for snapshot in snapshots:
        events.extend(engine.evaluate(snapshot))
        history.append(
            {
                "sequence": snapshot.sequence,
                "sim_time_s": snapshot.sim_time_s,
                "states": engine.states(),
            }
        )
    return tuple(events), tuple(history)


def build_sequence_events(
    *,
    alarm_events: tuple[DcsAlarmEvent, ...],
    observations: tuple[Observation, ...],
    inspection: InterventionProposal,
    switchover: InterventionProposal,
    decision: AuthorityDecision | None,
    receipt: ExecutionReceipt | None,
    config: PumpIncidentConfig,
) -> tuple[DcsSequenceEvent, ...]:
    events = [
        DcsSequenceEvent(
            event_id=make_event_id("dcs-soe", alarm.event_id),
            kind=DcsSequenceKind.ALARM,
            observed_at=alarm.observed_at,
            sim_time_s=alarm.sim_time_s,
            source_id=alarm.alarm_id,
            message=alarm.message,
            priority=alarm.priority,
            references=(alarm.event_id, alarm.source_snapshot_id),
        )
        for alarm in alarm_events
    ]
    for observation in observations:
        if observation.signal_class not in {
            "degradation-indication",
            "intervention-readback",
        }:
            continue
        kind = (
            DcsSequenceKind.READBACK
            if observation.signal_class == "intervention-readback"
            else DcsSequenceKind.OBSERVATION
        )
        message = (
            "Independent recovery readback recorded"
            if kind == DcsSequenceKind.READBACK
            else "Sustained P-101 degradation indication detected"
        )
        events.append(
            DcsSequenceEvent(
                event_id=make_event_id("dcs-soe", observation.observation_id),
                kind=kind,
                observed_at=observation.observed_at,
                sim_time_s=(observation.observed_at - config.start_at).total_seconds(),
                source_id=observation.subject_ref,
                message=message,
                references=(observation.observation_id,),
            )
        )
    for label, proposal in (("Inspection", inspection), ("Switchover", switchover)):
        events.append(
            DcsSequenceEvent(
                event_id=make_event_id("dcs-soe", proposal.proposal_id),
                kind=DcsSequenceKind.PROPOSAL,
                observed_at=proposal.created_at,
                sim_time_s=(proposal.created_at - config.start_at).total_seconds(),
                source_id=proposal.requested_by,
                message=f"{label} proposal created",
                references=(proposal.proposal_id, *proposal.evidence_refs),
            )
        )
    if decision is not None:
        events.append(
            DcsSequenceEvent(
                event_id=make_event_id("dcs-soe", decision.proposal_id, "authority"),
                kind=DcsSequenceKind.AUTHORITY,
                observed_at=decision.decided_at,
                sim_time_s=(decision.decided_at - config.start_at).total_seconds(),
                source_id=decision.actor_id,
                message=f"Switchover decision: {decision.decision}",
                references=(decision.proposal_id,),
            )
        )
    if receipt is not None:
        events.append(
            DcsSequenceEvent(
                event_id=make_event_id("dcs-soe", receipt.proposal_id, "execution"),
                kind=DcsSequenceKind.EXECUTION,
                observed_at=receipt.completed_at or receipt.accepted_at,
                sim_time_s=(
                    (receipt.completed_at or receipt.accepted_at) - config.start_at
                ).total_seconds(),
                source_id="refinery_sim.simulator-pump-executor",
                message=f"Simulator-only switchover {receipt.status}",
                references=tuple(
                    reference
                    for reference in (
                        receipt.proposal_id,
                        receipt.readback_observation_id,
                    )
                    if reference is not None
                ),
            )
        )
    return tuple(
        sorted(
            events,
            key=lambda event: (
                event.observed_at,
                _SEQUENCE_KIND_ORDER[event.kind],
                event.event_id,
            ),
        )
    )


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _load_observations(path: Path) -> tuple[Observation, ...]:
    return tuple(
        Observation.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def _json_bytes(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return (
        json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json_bytes(value))


def _write_jsonl(path: Path, values: tuple[Any, ...]) -> None:
    path.write_bytes(
        b"".join(
            json.dumps(
                value.model_dump(mode="json"),
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
            for value in values
        )
    )


def _sha256(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _historian_frame(
    snapshots: tuple[DcsTagSnapshot, ...],
    catalog: DcsTagCatalog,
) -> pd.DataFrame:
    definitions = {tag.tag_id: tag for tag in catalog.tags}
    return pd.DataFrame(
        [
            {
                "sim_time_s": sample.sim_time_s,
                "observed_at": sample.observed_at,
                "sequence": sample.sequence,
                "tag_id": sample.tag_id,
                "value": float(sample.value),
                "quality": sample.quality,
                "asset_id": definitions[sample.tag_id].asset_id,
                "kind": definitions[sample.tag_id].kind,
                "engineering_unit": definitions[sample.tag_id].engineering_unit,
                "source_observation_id": sample.source_observation_id,
            }
            for snapshot in snapshots
            for sample in snapshot.values
        ]
    )


def _render_console(operator_data: dict[str, Any]) -> str:
    template = (
        resource_files("refinery_sim.dcs")
        .joinpath("templates/operator_console.html")
        .read_text(encoding="utf-8")
    )
    embedded = json.dumps(
        operator_data,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).replace("<", "\\u003c")
    return template.replace("__DCS_DATA__", embedded)


def build_pump_dcs_package(
    run_dir: str | Path,
    out_dir: str | Path,
) -> DcsBuildResult:
    """Build a read-only DCS package from a verified pump-demo run."""

    source = Path(run_dir)
    out = Path(out_dir)
    verification: PumpDemoVerificationReport = verify_pump_demo(source)
    if verification.status != "valid" or verification.summary_digest is None:
        raise ValueError(
            "pump-demo package failed verification: " + "; ".join(verification.errors)
        )
    config = PumpIncidentConfig.model_validate(
        _load_json(source / "evaluation" / "scenario-config.json")
    )
    summary = _load_json(source / "summary.json")
    observations = _load_observations(source / "observations.jsonl")
    inspection = InterventionProposal.model_validate(
        _load_json(source / "inspection-proposal.json")
    )
    switchover = InterventionProposal.model_validate(
        _load_json(source / "switchover-proposal.json")
    )
    decision = (
        AuthorityDecision.model_validate(_load_json(source / "authority-decision.json"))
        if (source / "authority-decision.json").is_file()
        else None
    )
    receipt = (
        ExecutionReceipt.model_validate(_load_json(source / "execution-receipt.json"))
        if (source / "execution-receipt.json").is_file()
        else None
    )

    tag_catalog = build_pump_tag_catalog(config)
    alarm_catalog = build_pump_alarm_catalog(config, config.start_at)
    snapshots = build_tag_snapshots(
        observations,
        tag_catalog,
        config,
        verification.summary_digest,
    )
    alarm_events, alarm_state_history = process_alarms(snapshots, alarm_catalog)
    sequence_events = build_sequence_events(
        alarm_events=alarm_events,
        observations=observations,
        inspection=inspection,
        switchover=switchover,
        decision=decision,
        receipt=receipt,
        config=config,
    )
    # Imported after this adapter is initialized because the analytical input
    # builder reuses the side-effect-free tag catalog and snapshot mapping.
    from ..analytics.pump_replay import build_pump_condition_replay

    condition_replay = build_pump_condition_replay(source)

    out.mkdir(parents=True, exist_ok=True)
    output_files: dict[str, Path] = {
        "tag_catalog": out / "tag-catalog.json",
        "alarm_catalog": out / "alarm-catalog.json",
        "snapshots": out / "tag-snapshots.jsonl",
        "historian": out / "historian.parquet",
        "alarm_events": out / "alarm-events.jsonl",
        "sequence_events": out / "sequence-of-events.jsonl",
        "operator_data": out / "operator-data.json",
        "operator_console": out / "operator-console.html",
        "condition_observer_frame": out / "condition-observer-frame.json",
        "condition_catalog": out / "condition-cases.json",
        "condition_frames": out / "condition-input-frames.jsonl",
        "condition_assessments": out / "condition-assessments.jsonl",
        "condition_evaluation": out / "condition-evaluation.json",
    }
    _write_json(output_files["tag_catalog"], tag_catalog)
    _write_json(output_files["alarm_catalog"], alarm_catalog)
    _write_jsonl(output_files["snapshots"], snapshots)
    _historian_frame(snapshots, tag_catalog).to_parquet(
        output_files["historian"], index=False
    )
    _write_jsonl(output_files["alarm_events"], alarm_events)
    _write_jsonl(output_files["sequence_events"], sequence_events)
    _write_json(output_files["condition_observer_frame"], condition_replay.observer_frame)
    _write_json(output_files["condition_catalog"], condition_replay.catalog)
    _write_jsonl(output_files["condition_frames"], condition_replay.frames)
    _write_jsonl(output_files["condition_assessments"], condition_replay.assessments)
    _write_json(output_files["condition_evaluation"], condition_replay.evaluation)

    operator_data = {
        "metadata": {
            "scenario": summary["scenario"],
            "mode": verification.mode,
            "terminal_state": summary["terminal_state"],
            "source_summary_digest": verification.summary_digest,
            "read_only": True,
            "network_writes": 0,
            "scan_period_s": config.sample_every_s,
        },
        "tag_catalog": tag_catalog.model_dump(mode="json"),
        "alarm_catalog": alarm_catalog.model_dump(mode="json"),
        "snapshots": [snapshot.model_dump(mode="json") for snapshot in snapshots],
        "alarm_state_history": list(alarm_state_history),
        "alarm_events": [event.model_dump(mode="json") for event in alarm_events],
        "sequence_events": [event.model_dump(mode="json") for event in sequence_events],
        "switchover_proposal": switchover.model_dump(mode="json"),
        "authority_decision": decision.model_dump(mode="json") if decision else None,
        "execution_receipt": receipt.model_dump(mode="json") if receipt else None,
        "condition_replay": {
            "observer_frame": condition_replay.observer_frame.model_dump(mode="json"),
            "cases": [
                case.model_dump(mode="json") for case in condition_replay.catalog.cases
            ],
            "assessments": [
                assessment.model_dump(mode="json")
                for assessment in condition_replay.assessments
            ],
        },
        "summary": summary,
    }
    _write_json(output_files["operator_data"], operator_data)
    output_files["operator_console"].write_text(
        _render_console(operator_data), encoding="utf-8"
    )

    manifest_files = {
        path.relative_to(out).as_posix(): _sha256(path)
        for path in output_files.values()
    }
    manifest = DcsPackageManifest(
        package_id=make_event_id(
            "dcs-package",
            verification.summary_digest,
            verification.mode,
            tag_catalog.content_hash,
            alarm_catalog.content_hash,
        ),
        source_summary_digest=verification.summary_digest,
        mode=verification.mode,
        generated_at=config.start_at,
        tag_count=tag_catalog.tag_count,
        snapshot_count=len(snapshots),
        alarm_count=alarm_catalog.alarm_count,
        alarm_event_count=len(alarm_events),
        sequence_event_count=len(sequence_events),
        files=manifest_files,
    )
    output_files["manifest"] = out / "manifest.json"
    _write_json(output_files["manifest"], manifest)
    return DcsBuildResult(
        out_dir=out,
        files=output_files,
        manifest=manifest,
        tag_catalog=tag_catalog,
        alarm_catalog=alarm_catalog,
        snapshots=snapshots,
        alarm_events=alarm_events,
        sequence_events=sequence_events,
    )
