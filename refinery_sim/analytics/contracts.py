"""Typed contracts for evidence-aware condition assessment replay."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import Field, model_validator

from ..integrations.contracts import (
    Confidence,
    ContentHash,
    ContractModel,
    EventId,
    PayloadHash,
)


class AnalyticsEnum(str, Enum):
    """Stable serialized analytical enum."""


class ConditionState(AnalyticsEnum):
    HEALTHY = "healthy"
    DEGRADING = "degrading"
    CRITICAL = "critical"
    RECOVERING = "recovering"
    UNKNOWN = "unknown"


class AbstentionReason(AnalyticsEnum):
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    STALE_EVIDENCE = "stale_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    SENSOR_DRIFT_SUSPECTED = "sensor_drift_suspected"
    NOT_OBSERVABLE_WHILE_STOPPED = "not_observable_while_stopped"


class AssessmentRecommendation(AnalyticsEnum):
    MONITOR = "monitor"
    REQUEST_INSPECTION = "request_inspection"


class ObserverKind(AnalyticsEnum):
    OPERATIONS = "operations"
    INDEPENDENT_INSPECTION = "independent_inspection"


class ConditionCaseId(AnalyticsEnum):
    OBSERVED_DEGRADATION = "observed_degradation"
    SINGLE_SENSOR_DRIFT = "single_sensor_drift"
    TELEMETRY_GAP = "telemetry_gap"
    CONFLICTING_EVIDENCE = "conflicting_evidence"


class ObserverFrameDefinition(ContractModel):
    schema_name: Literal["observer_frame_definition"] = "observer_frame_definition"
    schema_version: Literal[1] = 1
    frame_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    asset_id: Literal["P-101"] = "P-101"
    query: str = Field(min_length=1)
    required_signals: tuple[str, ...]
    corroborating_signals: tuple[str, ...]
    max_evidence_age_s: float = Field(gt=0)
    allowed_recommendations: tuple[AssessmentRecommendation, ...]
    model_revision: str = Field(min_length=1)
    content_hash: ContentHash


class ConditionMeasurement(ContractModel):
    schema_name: Literal["condition_measurement"] = "condition_measurement"
    schema_version: Literal[1] = 1
    measurement_id: EventId
    tag_id: str = Field(min_length=1)
    observer_kind: ObserverKind
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    value: float | bool
    engineering_unit: str
    quality: Literal["good", "uncertain", "bad"] = "good"
    source_observation_id: str = Field(min_length=1)
    fixture_transform: str | None = None


class ConditionInputFrame(ContractModel):
    schema_name: Literal["condition_input_frame"] = "condition_input_frame"
    schema_version: Literal[1] = 1
    input_frame_id: EventId
    case_id: ConditionCaseId
    observer_frame_id: str = Field(min_length=1)
    sequence: int = Field(ge=1)
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    measurements: tuple[ConditionMeasurement, ...]

    @model_validator(mode="after")
    def require_coherent_measurements(self) -> ConditionInputFrame:
        tag_ids = [measurement.tag_id for measurement in self.measurements]
        if len(tag_ids) != len(set(tag_ids)):
            raise ValueError("condition frame tag IDs must be unique")
        if any(measurement.observed_at != self.observed_at for measurement in self.measurements):
            raise ValueError("measurement timestamp must match condition frame")
        if any(measurement.sim_time_s != self.sim_time_s for measurement in self.measurements):
            raise ValueError("measurement sim time must match condition frame")
        return self


class ConditionCaseDefinition(ContractModel):
    schema_name: Literal["condition_case_definition"] = "condition_case_definition"
    schema_version: Literal[1] = 1
    case_id: ConditionCaseId
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    fixture_rules: tuple[str, ...]
    evaluation_time_s: float = Field(ge=0)
    expected_state: ConditionState
    expected_abstention_reason: AbstentionReason | None = None
    uses_hidden_truth_as_input: Literal[False] = False


class ConditionReplayCatalog(ContractModel):
    schema_name: Literal["condition_replay_catalog"] = "condition_replay_catalog"
    schema_version: Literal[1] = 1
    generated_at: datetime
    observer_frame: ObserverFrameDefinition
    case_count: int = Field(ge=1)
    cases: tuple[ConditionCaseDefinition, ...]
    content_hash: ContentHash

    @model_validator(mode="after")
    def require_case_consistency(self) -> ConditionReplayCatalog:
        if self.case_count != len(self.cases):
            raise ValueError("case_count must match cases")
        case_ids = [case.case_id for case in self.cases]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("condition case IDs must be unique")
        return self


class AssetConditionAssessment(ContractModel):
    schema_name: Literal["asset_condition_assessment"] = "asset_condition_assessment"
    schema_version: Literal[1] = 1
    assessment_id: EventId
    case_id: ConditionCaseId
    observer_frame_id: str = Field(min_length=1)
    input_frame_id: EventId
    asset_id: Literal["P-101"] = "P-101"
    sequence: int = Field(ge=1)
    assessed_at: datetime
    sim_time_s: float = Field(ge=0)
    state: ConditionState
    confidence: Confidence
    uncertainty: Confidence
    abstained: bool
    abstention_reason: AbstentionReason | None = None
    evidence_refs: tuple[EventId, ...]
    source_observation_refs: tuple[str, ...]
    missing_signals: tuple[str, ...] = ()
    conflicting_signals: tuple[str, ...] = ()
    valid_until: datetime
    model_revision: str = Field(min_length=1)
    recommendation: AssessmentRecommendation
    explanation: str = Field(min_length=1)
    process_write_count: Literal[0] = 0

    @model_validator(mode="after")
    def require_assessment_consistency(self) -> AssetConditionAssessment:
        if abs(self.confidence + self.uncertainty - 1.0) > 1e-9:
            raise ValueError("confidence and uncertainty must sum to one")
        if self.valid_until <= self.assessed_at:
            raise ValueError("valid_until must be later than assessed_at")
        if self.abstained != (self.abstention_reason is not None):
            raise ValueError("abstention reason must match abstained state")
        if self.state == ConditionState.UNKNOWN.value and not self.abstained:
            raise ValueError("unknown assessments must abstain")
        if self.state != ConditionState.UNKNOWN.value and self.abstained:
            raise ValueError("abstaining assessments must report unknown state")
        if not self.evidence_refs:
            raise ValueError("assessment requires evidence references")
        return self


class ConditionCaseEvaluation(ContractModel):
    schema_name: Literal["condition_case_evaluation"] = "condition_case_evaluation"
    schema_version: Literal[1] = 1
    case_id: ConditionCaseId
    evaluation_time_s: float = Field(ge=0)
    assessment_id: EventId
    expected_state: ConditionState
    actual_state: ConditionState
    expected_abstention_reason: AbstentionReason | None = None
    actual_abstention_reason: AbstentionReason | None = None
    first_degrading_time_s: float | None = Field(default=None, ge=0)
    evidence_count: int = Field(ge=1)
    truth_scoring_applied: bool
    truth_alignment_passed: bool | None = None
    passed: bool

    @model_validator(mode="after")
    def require_truth_scoring_consistency(self) -> ConditionCaseEvaluation:
        if self.truth_scoring_applied != (self.truth_alignment_passed is not None):
            raise ValueError("truth alignment must be present only when truth scoring applies")
        return self


class ConditionEvaluationReport(ContractModel):
    schema_name: Literal["condition_evaluation_report"] = "condition_evaluation_report"
    schema_version: Literal[1] = 1
    source_summary_digest: PayloadHash
    truth_artifact_digest: PayloadHash
    generated_at: datetime
    model_revision: str = Field(min_length=1)
    case_count: int = Field(ge=1)
    passed_count: int = Field(ge=0)
    appropriate_abstention_count: int = Field(ge=0)
    hidden_truth_used_only_for_scoring: Literal[True] = True
    hidden_truth_serialized: Literal[False] = False
    evaluations: tuple[ConditionCaseEvaluation, ...]

    @model_validator(mode="after")
    def require_evaluation_counts(self) -> ConditionEvaluationReport:
        if self.case_count != len(self.evaluations):
            raise ValueError("case_count must match evaluations")
        if self.passed_count != sum(item.passed for item in self.evaluations):
            raise ValueError("passed_count must match evaluations")
        return self


class ConditionPackageManifest(ContractModel):
    schema_name: Literal["condition_package_manifest"] = "condition_package_manifest"
    schema_version: Literal[1] = 1
    package_id: EventId
    source_summary_digest: PayloadHash
    generated_at: datetime
    model_revision: str = Field(min_length=1)
    case_count: int = Field(ge=1)
    input_frame_count: int = Field(ge=1)
    assessment_count: int = Field(ge=1)
    passed_evaluation_count: int = Field(ge=0)
    read_only: Literal[True] = True
    network_writes: Literal[0] = 0
    process_writes: Literal[0] = 0
    files: dict[str, PayloadHash]


ANALYTICS_SCHEMA_MODELS: tuple[type[ContractModel], ...] = (
    ObserverFrameDefinition,
    ConditionMeasurement,
    ConditionInputFrame,
    ConditionCaseDefinition,
    ConditionReplayCatalog,
    AssetConditionAssessment,
    ConditionCaseEvaluation,
    ConditionEvaluationReport,
    ConditionPackageManifest,
)
