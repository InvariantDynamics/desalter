"""Deterministic condition assessment with explicit uncertainty and abstention."""
from __future__ import annotations

from datetime import timedelta

from ..integrations.contracts import make_event_id
from .contracts import (
    AbstentionReason,
    AssetConditionAssessment,
    AssessmentRecommendation,
    ConditionInputFrame,
    ConditionMeasurement,
    ConditionState,
    ObserverFrameDefinition,
)

P101_TEMPERATURE_TAG = "P101.BRG_TI_01.PV"
P101_VIBRATION_TAG = "P101.BRG_VI_01.PV"
P101_RUN_TAG = "P101.RUN_STS"
P101_INSPECTION_THERMAL_TAG = "P101.INSPECTION_THERMAL_DELTA.PV"
P101_INSPECTION_MOTION_TAG = "P101.INSPECTION_MOTION_SCORE.PV"


class ConditionAssessmentEngine:
    """Assess one observer frame without reading simulator ground truth."""

    def __init__(
        self,
        *,
        observer_frame: ObserverFrameDefinition,
        bearing_temperature_threshold_k: float,
        vibration_threshold_mm_s: float,
        inspection_thermal_threshold_k: float,
        inspection_motion_threshold: float,
    ):
        self.observer_frame = observer_frame
        self.bearing_temperature_threshold_k = bearing_temperature_threshold_k
        self.vibration_threshold_mm_s = vibration_threshold_mm_s
        self.inspection_thermal_threshold_k = inspection_thermal_threshold_k
        self.inspection_motion_threshold = inspection_motion_threshold
        self._latest: dict[str, ConditionMeasurement] = {}

    def assess(self, frame: ConditionInputFrame) -> AssetConditionAssessment:
        current = {measurement.tag_id: measurement for measurement in frame.measurements}
        self._latest.update(current)
        required = (
            P101_TEMPERATURE_TAG,
            P101_VIBRATION_TAG,
            P101_RUN_TAG,
        )
        missing = tuple(tag for tag in required if tag not in current)
        unavailable = tuple(tag for tag in required if tag not in self._latest)
        stale = tuple(
            tag
            for tag in missing
            if tag in self._latest
            and frame.sim_time_s - self._latest[tag].sim_time_s
            > self.observer_frame.max_evidence_age_s
        )
        evidence_measurements = [
            self._latest[tag] for tag in required if tag in self._latest
        ]
        evidence_measurements.extend(
            current[tag]
            for tag in (
                P101_INSPECTION_THERMAL_TAG,
                P101_INSPECTION_MOTION_TAG,
            )
            if tag in current
        )

        if unavailable:
            return self._assessment(
                frame,
                evidence_measurements or list(frame.measurements),
                state=ConditionState.UNKNOWN,
                confidence=0.20,
                reason=AbstentionReason.INSUFFICIENT_EVIDENCE,
                missing_signals=unavailable,
                recommendation=AssessmentRecommendation.MONITOR,
                explanation="Required operational evidence has not been observed.",
            )
        if stale:
            return self._assessment(
                frame,
                evidence_measurements,
                state=ConditionState.UNKNOWN,
                confidence=0.25,
                reason=AbstentionReason.STALE_EVIDENCE,
                missing_signals=stale,
                recommendation=AssessmentRecommendation.MONITOR,
                explanation="A required signal is older than the observer-frame freshness limit.",
            )

        running = bool(self._latest[P101_RUN_TAG].value)
        if not running:
            return self._assessment(
                frame,
                evidence_measurements,
                state=ConditionState.UNKNOWN,
                confidence=0.30,
                reason=AbstentionReason.NOT_OBSERVABLE_WHILE_STOPPED,
                recommendation=AssessmentRecommendation.MONITOR,
                explanation=(
                    "P-101 is stopped; low temperature and vibration cannot establish repair."
                ),
            )

        temperature = float(self._latest[P101_TEMPERATURE_TAG].value)
        vibration = float(self._latest[P101_VIBRATION_TAG].value)
        temperature_high = temperature >= self.bearing_temperature_threshold_k
        vibration_high = vibration >= self.vibration_threshold_mm_s
        inspection_present = all(
            tag in current
            for tag in (
                P101_INSPECTION_THERMAL_TAG,
                P101_INSPECTION_MOTION_TAG,
            )
        )
        inspection_confirmed = bool(
            inspection_present
            and float(current[P101_INSPECTION_THERMAL_TAG].value)
            >= self.inspection_thermal_threshold_k
            and float(current[P101_INSPECTION_MOTION_TAG].value)
            >= self.inspection_motion_threshold
        )

        if temperature_high and vibration_high:
            if inspection_present and not inspection_confirmed:
                return self._assessment(
                    frame,
                    evidence_measurements,
                    state=ConditionState.UNKNOWN,
                    confidence=0.20,
                    reason=AbstentionReason.CONFLICTING_EVIDENCE,
                    conflicting_signals=(
                        P101_TEMPERATURE_TAG,
                        P101_VIBRATION_TAG,
                        P101_INSPECTION_THERMAL_TAG,
                        P101_INSPECTION_MOTION_TAG,
                    ),
                    recommendation=AssessmentRecommendation.REQUEST_INSPECTION,
                    explanation=(
                        "Operational degradation signals conflict with independent inspection."
                    ),
                )
            return self._assessment(
                frame,
                evidence_measurements,
                state=ConditionState.DEGRADING,
                confidence=0.95 if inspection_confirmed else 0.82,
                recommendation=(
                    AssessmentRecommendation.MONITOR
                    if inspection_confirmed
                    else AssessmentRecommendation.REQUEST_INSPECTION
                ),
                explanation=(
                    "Independent inspection corroborates sustained temperature and vibration."
                    if inspection_confirmed
                    else "Temperature and vibration jointly exceed the assessment thresholds."
                ),
            )
        if vibration_high and not temperature_high:
            return self._assessment(
                frame,
                evidence_measurements,
                state=ConditionState.UNKNOWN,
                confidence=0.35,
                reason=AbstentionReason.SENSOR_DRIFT_SUSPECTED,
                conflicting_signals=(P101_TEMPERATURE_TAG, P101_VIBRATION_TAG),
                recommendation=AssessmentRecommendation.REQUEST_INSPECTION,
                explanation=(
                    "Vibration rises without thermal corroboration; sensor drift is plausible."
                ),
            )
        if temperature_high != vibration_high:
            return self._assessment(
                frame,
                evidence_measurements,
                state=ConditionState.UNKNOWN,
                confidence=0.30,
                reason=AbstentionReason.CONFLICTING_EVIDENCE,
                conflicting_signals=(P101_TEMPERATURE_TAG, P101_VIBRATION_TAG),
                recommendation=AssessmentRecommendation.REQUEST_INSPECTION,
                explanation="The required operational signals do not agree.",
            )
        return self._assessment(
            frame,
            evidence_measurements,
            state=ConditionState.HEALTHY,
            confidence=0.90,
            recommendation=AssessmentRecommendation.MONITOR,
            explanation="Temperature and vibration remain below the assessment thresholds.",
        )

    def _assessment(
        self,
        frame: ConditionInputFrame,
        evidence: list[ConditionMeasurement],
        *,
        state: ConditionState,
        confidence: float,
        recommendation: AssessmentRecommendation,
        explanation: str,
        reason: AbstentionReason | None = None,
        missing_signals: tuple[str, ...] = (),
        conflicting_signals: tuple[str, ...] = (),
    ) -> AssetConditionAssessment:
        ordered = tuple(sorted(evidence, key=lambda item: item.tag_id))
        return AssetConditionAssessment(
            assessment_id=make_event_id(
                "condition-assessment",
                self.observer_frame.model_revision,
                frame.case_id,
                frame.input_frame_id,
                state.value,
                reason.value if reason else "none",
            ),
            case_id=frame.case_id,
            observer_frame_id=self.observer_frame.frame_id,
            input_frame_id=frame.input_frame_id,
            sequence=frame.sequence,
            assessed_at=frame.observed_at,
            sim_time_s=frame.sim_time_s,
            state=state,
            confidence=confidence,
            uncertainty=1.0 - confidence,
            abstained=reason is not None,
            abstention_reason=reason,
            evidence_refs=tuple(item.measurement_id for item in ordered),
            source_observation_refs=tuple(
                sorted({item.source_observation_id for item in ordered})
            ),
            missing_signals=missing_signals,
            conflicting_signals=conflicting_signals,
            valid_until=frame.observed_at
            + timedelta(seconds=self.observer_frame.max_evidence_age_s),
            model_revision=self.observer_frame.model_revision,
            recommendation=recommendation,
            explanation=explanation,
        )
