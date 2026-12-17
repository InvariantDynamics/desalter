"""Verified pump observations to deterministic condition-replay artifacts."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ..dcs.pump_adapter import build_pump_tag_catalog, build_tag_snapshots
from ..demos.pump_incident import PumpIncidentConfig
from ..demos.verification import verify_pump_demo
from ..integrations.contracts import Observation, content_hash, make_event_id
from .condition import (
    P101_INSPECTION_MOTION_TAG,
    P101_INSPECTION_THERMAL_TAG,
    P101_RUN_TAG,
    P101_TEMPERATURE_TAG,
    P101_VIBRATION_TAG,
    ConditionAssessmentEngine,
)
from .contracts import (
    AbstentionReason,
    AssetConditionAssessment,
    AssessmentRecommendation,
    ConditionCaseDefinition,
    ConditionCaseEvaluation,
    ConditionCaseId,
    ConditionEvaluationReport,
    ConditionInputFrame,
    ConditionMeasurement,
    ConditionPackageManifest,
    ConditionReplayCatalog,
    ConditionState,
    ObserverFrameDefinition,
    ObserverKind,
)

MODEL_REVISION = "refinery.condition_rules.v1"
OBSERVER_FRAME_ID = "refinery.p101.condition_fusion.v1"


@dataclass(frozen=True)
class ConditionReplayResult:
    observer_frame: ObserverFrameDefinition
    catalog: ConditionReplayCatalog
    frames: tuple[ConditionInputFrame, ...]
    assessments: tuple[AssetConditionAssessment, ...]
    evaluation: ConditionEvaluationReport
    source_summary_digest: str


@dataclass(frozen=True)
class ConditionPackageResult:
    out_dir: Path
    files: dict[str, Path]
    manifest: ConditionPackageManifest
    replay: ConditionReplayResult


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


def _sha256(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _observer_frame(config: PumpIncidentConfig) -> ObserverFrameDefinition:
    core = {
        "frame_id": OBSERVER_FRAME_ID,
        "display_name": "P-101 operations and maintenance condition frame",
        "asset_id": "P-101",
        "query": "What condition is P-101 in, with what evidence and uncertainty?",
        "required_signals": [
            P101_TEMPERATURE_TAG,
            P101_VIBRATION_TAG,
            P101_RUN_TAG,
        ],
        "corroborating_signals": [
            P101_INSPECTION_THERMAL_TAG,
            P101_INSPECTION_MOTION_TAG,
        ],
        "max_evidence_age_s": config.sample_every_s * 2.0,
        "allowed_recommendations": ["monitor", "request_inspection"],
        "model_revision": MODEL_REVISION,
    }
    return ObserverFrameDefinition(
        **core,
        content_hash=content_hash(core),
    )


def _measurement(
    *,
    case_id: ConditionCaseId,
    tag_id: str,
    observer_kind: ObserverKind,
    observed_at: datetime,
    sim_time_s: float,
    value: float | bool,
    engineering_unit: str,
    source_observation_id: str,
    fixture_transform: str | None = None,
) -> ConditionMeasurement:
    return ConditionMeasurement(
        measurement_id=make_event_id(
            "condition-measurement",
            case_id.value,
            tag_id,
            observed_at.isoformat(),
            value,
            source_observation_id,
            fixture_transform or "direct",
        ),
        tag_id=tag_id,
        observer_kind=observer_kind,
        observed_at=observed_at,
        sim_time_s=sim_time_s,
        value=value,
        engineering_unit=engineering_unit,
        source_observation_id=source_observation_id,
        fixture_transform=fixture_transform,
    )


def _base_measurements(
    *,
    observations: tuple[Observation, ...],
    config: PumpIncidentConfig,
    source_summary_digest: str,
) -> tuple[tuple[ConditionMeasurement, ...], ...]:
    tag_catalog = build_pump_tag_catalog(config)
    snapshots = build_tag_snapshots(
        observations,
        tag_catalog,
        config,
        source_summary_digest,
    )
    definition_by_tag = {tag.tag_id: tag for tag in tag_catalog.tags}
    inspection_by_time: dict[datetime, list[Observation]] = {}
    for observation in observations:
        if not observation.provenance.source_ref.endswith(
            "quest-inspection-1.telemetry.batch"
        ):
            continue
        inspection_by_time.setdefault(observation.observed_at, []).append(observation)

    frames: list[tuple[ConditionMeasurement, ...]] = []
    for snapshot in snapshots:
        selected = {
            sample.tag_id: sample
            for sample in snapshot.values
            if sample.tag_id
            in {P101_TEMPERATURE_TAG, P101_VIBRATION_TAG, P101_RUN_TAG}
        }
        measurements = [
            _measurement(
                case_id=ConditionCaseId.OBSERVED_DEGRADATION,
                tag_id=tag_id,
                observer_kind=ObserverKind.OPERATIONS,
                observed_at=snapshot.observed_at,
                sim_time_s=snapshot.sim_time_s,
                value=sample.value,
                engineering_unit=definition_by_tag[tag_id].engineering_unit,
                source_observation_id=sample.source_observation_id,
            )
            for tag_id, sample in sorted(selected.items())
        ]
        for observation in inspection_by_time.get(snapshot.observed_at, []):
            if not isinstance(observation.value, dict):
                continue
            source_tag = observation.value.get("measurement")
            value = observation.value.get("value")
            mapped = {
                "THERMAL.DELTA.T.01": (
                    P101_INSPECTION_THERMAL_TAG,
                    "K",
                ),
                "ABNORMAL.MOTION.SCORE.01": (
                    P101_INSPECTION_MOTION_TAG,
                    "score",
                ),
            }.get(source_tag)
            if mapped is None or not isinstance(value, (int, float)):
                continue
            tag_id, unit = mapped
            measurements.append(
                _measurement(
                    case_id=ConditionCaseId.OBSERVED_DEGRADATION,
                    tag_id=tag_id,
                    observer_kind=ObserverKind.INDEPENDENT_INSPECTION,
                    observed_at=snapshot.observed_at,
                    sim_time_s=snapshot.sim_time_s,
                    value=float(value),
                    engineering_unit=unit,
                    source_observation_id=observation.observation_id,
                )
            )
        frames.append(tuple(sorted(measurements, key=lambda item: item.tag_id)))
    return tuple(frames)


def _case_definitions(
    config: PumpIncidentConfig,
    evaluation_time_s: float,
) -> tuple[ConditionCaseDefinition, ...]:
    return (
        ConditionCaseDefinition(
            case_id=ConditionCaseId.OBSERVED_DEGRADATION,
            title="Observed degradation",
            description="Verified operational and inspection observations are replayed unchanged.",
            fixture_rules=("No analytical input transform.",),
            evaluation_time_s=evaluation_time_s,
            expected_state=ConditionState.DEGRADING,
        ),
        ConditionCaseDefinition(
            case_id=ConditionCaseId.SINGLE_SENSOR_DRIFT,
            title="Single-sensor drift",
            description="Vibration drifts upward while thermal evidence stays normal.",
            fixture_rules=(
                "Hold P-101 temperature at the healthy observed baseline.",
                "Apply a deterministic ramp only to the vibration measurement.",
                "Remove independent inspection from this fixture.",
            ),
            evaluation_time_s=evaluation_time_s,
            expected_state=ConditionState.UNKNOWN,
            expected_abstention_reason=AbstentionReason.SENSOR_DRIFT_SUSPECTED,
        ),
        ConditionCaseDefinition(
            case_id=ConditionCaseId.TELEMETRY_GAP,
            title="Telemetry gap",
            description="P-101 vibration becomes unavailable before the assessment point.",
            fixture_rules=(
                "Remove vibration measurements beginning 150 seconds before evaluation.",
            ),
            evaluation_time_s=evaluation_time_s,
            expected_state=ConditionState.UNKNOWN,
            expected_abstention_reason=AbstentionReason.STALE_EVIDENCE,
        ),
        ConditionCaseDefinition(
            case_id=ConditionCaseId.CONFLICTING_EVIDENCE,
            title="Conflicting evidence",
            description="Operational degradation signals conflict with independent inspection.",
            fixture_rules=(
                "Retain operational temperature and vibration.",
                "Set inspection thermal and motion values below confirmation thresholds.",
            ),
            evaluation_time_s=evaluation_time_s,
            expected_state=ConditionState.UNKNOWN,
            expected_abstention_reason=AbstentionReason.CONFLICTING_EVIDENCE,
        ),
    )


def _transformed_frames(
    *,
    base: tuple[tuple[ConditionMeasurement, ...], ...],
    case: ConditionCaseDefinition,
    config: PumpIncidentConfig,
) -> tuple[ConditionInputFrame, ...]:
    healthy = [
        measurement
        for measurements in base
        for measurement in measurements
        if measurement.sim_time_s <= config.degradation_start_s
        and measurement.tag_id in {P101_TEMPERATURE_TAG, P101_VIBRATION_TAG}
    ]
    baseline_temperature = sum(
        float(item.value) for item in healthy if item.tag_id == P101_TEMPERATURE_TAG
    ) / sum(item.tag_id == P101_TEMPERATURE_TAG for item in healthy)
    baseline_vibration = sum(
        float(item.value) for item in healthy if item.tag_id == P101_VIBRATION_TAG
    ) / sum(item.tag_id == P101_VIBRATION_TAG for item in healthy)
    frames: list[ConditionInputFrame] = []
    for sequence, measurements in enumerate(base, 1):
        transformed: list[ConditionMeasurement] = []
        for source in measurements:
            value = source.value
            rule: str | None = None
            if case.case_id == ConditionCaseId.SINGLE_SENSOR_DRIFT.value:
                if source.observer_kind == ObserverKind.INDEPENDENT_INSPECTION.value:
                    continue
                if source.tag_id == P101_TEMPERATURE_TAG and source.sim_time_s >= config.degradation_start_s:
                    value = min(
                        baseline_temperature,
                        config.detection.bearing_temperature_k - 8.0,
                    )
                    rule = "healthy_temperature_baseline"
                elif source.tag_id == P101_VIBRATION_TAG and source.sim_time_s >= config.degradation_start_s:
                    denominator = max(
                        1.0,
                        case.evaluation_time_s - config.degradation_start_s,
                    )
                    progress = min(
                        1.0,
                        (source.sim_time_s - config.degradation_start_s) / denominator,
                    )
                    value = baseline_vibration + progress * (
                        config.detection.vibration_rms_mm_s
                        + 1.0
                        - baseline_vibration
                    )
                    rule = "single_vibration_sensor_ramp"
            elif (
                case.case_id == ConditionCaseId.TELEMETRY_GAP.value
                and source.tag_id == P101_VIBRATION_TAG
                and source.sim_time_s >= case.evaluation_time_s - 150.0
            ):
                continue
            elif case.case_id == ConditionCaseId.CONFLICTING_EVIDENCE.value:
                if source.tag_id == P101_INSPECTION_THERMAL_TAG:
                    value = max(0.0, config.inspection.min_thermal_delta_k - 10.0)
                    rule = "nonconfirming_inspection_thermal"
                elif source.tag_id == P101_INSPECTION_MOTION_TAG:
                    value = max(0.0, config.inspection.min_abnormal_motion_score - 0.20)
                    rule = "nonconfirming_inspection_motion"
            transformed.append(
                _measurement(
                    case_id=ConditionCaseId(case.case_id),
                    tag_id=source.tag_id,
                    observer_kind=ObserverKind(source.observer_kind),
                    observed_at=source.observed_at,
                    sim_time_s=source.sim_time_s,
                    value=value,
                    engineering_unit=source.engineering_unit,
                    source_observation_id=source.source_observation_id,
                    fixture_transform=rule,
                )
            )
        observed_at = measurements[0].observed_at
        sim_time_s = measurements[0].sim_time_s
        input_frame_id = make_event_id(
            "condition-input-frame",
            case.case_id,
            sequence,
            observed_at.isoformat(),
            *(item.measurement_id for item in transformed),
        )
        frames.append(
            ConditionInputFrame(
                input_frame_id=input_frame_id,
                case_id=case.case_id,
                observer_frame_id=OBSERVER_FRAME_ID,
                sequence=sequence,
                observed_at=observed_at,
                sim_time_s=sim_time_s,
                measurements=tuple(sorted(transformed, key=lambda item: item.tag_id)),
            )
        )
    return tuple(frames)


def _assess_case(
    frames: tuple[ConditionInputFrame, ...],
    observer_frame: ObserverFrameDefinition,
    config: PumpIncidentConfig,
) -> tuple[AssetConditionAssessment, ...]:
    engine = ConditionAssessmentEngine(
        observer_frame=observer_frame,
        bearing_temperature_threshold_k=config.detection.bearing_temperature_k,
        vibration_threshold_mm_s=config.detection.vibration_rms_mm_s,
        inspection_thermal_threshold_k=config.inspection.min_thermal_delta_k,
        inspection_motion_threshold=config.inspection.min_abnormal_motion_score,
    )
    return tuple(engine.assess(frame) for frame in frames)


def _evaluate(
    *,
    cases: tuple[ConditionCaseDefinition, ...],
    assessments: tuple[AssetConditionAssessment, ...],
    truth_path: Path,
    config: PumpIncidentConfig,
    source_summary_digest: str,
) -> ConditionEvaluationReport:
    truth = pd.read_parquet(truth_path)
    p101_truth = truth[truth["asset_id"] == "P-101"].sort_values("time_s")
    evaluations: list[ConditionCaseEvaluation] = []
    for case in cases:
        case_assessments = [
            assessment
            for assessment in assessments
            if assessment.case_id == case.case_id
        ]
        target = next(
            assessment
            for assessment in case_assessments
            if assessment.sim_time_s == case.evaluation_time_s
        )
        first_degrading = next(
            (
                assessment.sim_time_s
                for assessment in case_assessments
                if assessment.state == ConditionState.DEGRADING.value
            ),
            None,
        )
        truth_scoring_applied = (
            case.case_id == ConditionCaseId.OBSERVED_DEGRADATION.value
        )
        truth_alignment: bool | None = None
        if truth_scoring_applied:
            initial = p101_truth.iloc[0]
            target_truth = p101_truth[p101_truth["time_s"] == case.evaluation_time_s].iloc[0]
            truth_alignment = bool(
                target_truth["bearing_wear"] > initial["bearing_wear"]
                and target_truth["running"]
                and target.state == ConditionState.DEGRADING.value
            )
        behavior_passed = bool(
            target.state == case.expected_state
            and target.abstention_reason == case.expected_abstention_reason
        )
        evaluations.append(
            ConditionCaseEvaluation(
                case_id=case.case_id,
                evaluation_time_s=case.evaluation_time_s,
                assessment_id=target.assessment_id,
                expected_state=case.expected_state,
                actual_state=target.state,
                expected_abstention_reason=case.expected_abstention_reason,
                actual_abstention_reason=target.abstention_reason,
                first_degrading_time_s=first_degrading,
                evidence_count=len(target.evidence_refs),
                truth_scoring_applied=truth_scoring_applied,
                truth_alignment_passed=truth_alignment,
                passed=behavior_passed and (truth_alignment is not False),
            )
        )
    return ConditionEvaluationReport(
        source_summary_digest=source_summary_digest,
        truth_artifact_digest=_sha256(truth_path),
        generated_at=config.start_at,
        model_revision=MODEL_REVISION,
        case_count=len(evaluations),
        passed_count=sum(item.passed for item in evaluations),
        appropriate_abstention_count=sum(
            item.actual_state == ConditionState.UNKNOWN.value
            and item.actual_abstention_reason == item.expected_abstention_reason
            for item in evaluations
            if item.expected_state == ConditionState.UNKNOWN.value
        ),
        evaluations=tuple(evaluations),
    )


def build_pump_condition_replay(run_dir: str | Path) -> ConditionReplayResult:
    """Build the four analytical replays from a verified pump-demo package."""

    source = Path(run_dir)
    verification = verify_pump_demo(source)
    if verification.status != "valid" or verification.summary_digest is None:
        raise ValueError(
            "pump-demo package failed verification: " + "; ".join(verification.errors)
        )
    config = PumpIncidentConfig.model_validate(
        _load_json(source / "evaluation" / "scenario-config.json")
    )
    summary = _load_json(source / "summary.json")
    observations = _load_observations(source / "observations.jsonl")
    evaluation_time_s = summary.get("inspection_time_s")
    if not isinstance(evaluation_time_s, (int, float)):
        raise ValueError("pump-demo summary has no inspection evaluation time")
    observer_frame = _observer_frame(config)
    cases = _case_definitions(config, float(evaluation_time_s))
    base = _base_measurements(
        observations=observations,
        config=config,
        source_summary_digest=verification.summary_digest,
    )
    all_frames: list[ConditionInputFrame] = []
    all_assessments: list[AssetConditionAssessment] = []
    for case in cases:
        case_frames = _transformed_frames(base=base, case=case, config=config)
        all_frames.extend(case_frames)
        all_assessments.extend(_assess_case(case_frames, observer_frame, config))
    catalog_core = {
        "generated_at": config.start_at.isoformat(),
        "observer_frame": observer_frame.model_dump(mode="json"),
        "cases": [case.model_dump(mode="json") for case in cases],
    }
    catalog = ConditionReplayCatalog(
        generated_at=config.start_at,
        observer_frame=observer_frame,
        case_count=len(cases),
        cases=cases,
        content_hash=content_hash(catalog_core),
    )
    evaluation = _evaluate(
        cases=cases,
        assessments=tuple(all_assessments),
        truth_path=source / "evaluation" / "ground_truth.parquet",
        config=config,
        source_summary_digest=verification.summary_digest,
    )
    return ConditionReplayResult(
        observer_frame=observer_frame,
        catalog=catalog,
        frames=tuple(all_frames),
        assessments=tuple(all_assessments),
        evaluation=evaluation,
        source_summary_digest=verification.summary_digest,
    )


def _json_bytes(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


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


def write_condition_replay_package(
    replay: ConditionReplayResult,
    out_dir: str | Path,
) -> ConditionPackageResult:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "observer_frame": out / "observer-frame.json",
        "catalog": out / "condition-cases.json",
        "frames": out / "condition-input-frames.jsonl",
        "assessments": out / "condition-assessments.jsonl",
        "evaluation": out / "condition-evaluation.json",
    }
    _write_json(files["observer_frame"], replay.observer_frame)
    _write_json(files["catalog"], replay.catalog)
    _write_jsonl(files["frames"], replay.frames)
    _write_jsonl(files["assessments"], replay.assessments)
    _write_json(files["evaluation"], replay.evaluation)
    manifest_files = {
        path.relative_to(out).as_posix(): _sha256(path) for path in files.values()
    }
    manifest = ConditionPackageManifest(
        package_id=make_event_id(
            "condition-package",
            replay.source_summary_digest,
            replay.catalog.content_hash,
            MODEL_REVISION,
        ),
        source_summary_digest=replay.source_summary_digest,
        generated_at=replay.catalog.generated_at,
        model_revision=MODEL_REVISION,
        case_count=replay.catalog.case_count,
        input_frame_count=len(replay.frames),
        assessment_count=len(replay.assessments),
        passed_evaluation_count=replay.evaluation.passed_count,
        files=manifest_files,
    )
    files["manifest"] = out / "manifest.json"
    _write_json(files["manifest"], manifest)
    return ConditionPackageResult(
        out_dir=out,
        files=files,
        manifest=manifest,
        replay=replay,
    )


def build_pump_condition_package(
    run_dir: str | Path,
    out_dir: str | Path,
) -> ConditionPackageResult:
    return write_condition_replay_package(
        build_pump_condition_replay(run_dir),
        out_dir,
    )
