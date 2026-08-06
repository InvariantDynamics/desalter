"""Refinery-owned integration contracts for the Resonance Systems stack.

The simulator owns these physical-asset and evidence contracts.  Adapters may
translate them into HSP, Horizon, DKM, or TypedWorld contracts, but the process
model does not import those services or assume that they are available.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from enum import Enum
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

SCHEMA_VERSION = 1
OBSERVATION_SCHEMA_VERSION = "observation.v1"
HSP_SCHEMA_VERSION = "hsp.v1"
HSP_HANDOFF_SCHEMA_VERSION = "hsp.observer_handoff.v1"

EVENT_ID_PATTERN = r"^evt_[0-9a-f]{64}$"
SHA256_PATTERN = r"^sha256:[0-9a-f]{64}$"
CONTENT_HASH_PATTERN = r"^[0-9a-f]{64}$"
SUBJECT_TOKEN_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

EventId = Annotated[str, Field(pattern=EVENT_ID_PATTERN)]
PayloadHash = Annotated[str, Field(pattern=SHA256_PATTERN)]
ContentHash = Annotated[str, Field(pattern=CONTENT_HASH_PATTERN)]
NonNegativeInt = Annotated[int, Field(ge=0)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]

DENSE_PAYLOAD_FIELD_NAMES = frozenset(
    {
        "image_bytes",
        "image_raw",
        "lidar_bytes",
        "lidar_raw",
        "pointcloud_bytes",
        "raw_bytes",
        "raw_image",
        "raw_lidar",
    }
)


class ContractEnum(str, Enum):
    """String enum with stable serialized values."""


class SourceKind(ContractEnum):
    SIMULATOR = "simulator"
    REPLAY = "replay"
    PHYSICAL = "physical"


class EvidenceClass(ContractEnum):
    OBSERVED = "observed"
    DERIVED = "derived"
    SIMULATOR_GROUND_TRUTH = "simulator_ground_truth"


class InteractionMode(ContractEnum):
    READ = "read"
    WRITE = "write"
    CONTROL = "control"
    OBSERVE = "observe"


class InteractionProtocol(ContractEnum):
    HTTP = "http"
    NATS = "nats"
    UI = "ui"


class SafetyClass(ContractEnum):
    SAFE = "safe"
    GUARDED = "guarded"
    DANGEROUS = "dangerous"


class ExecutionClass(ContractEnum):
    MONITOR_ONLY = "monitor_only"
    PROPOSAL_ONLY = "proposal_only"
    APPROVAL_REQUIRED = "approval_required"
    FORBIDDEN = "forbidden"


class ProposalState(ContractEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    EXECUTED = "executed"


class AuthorityDecisionValue(ContractEnum):
    ALLOW = "allow"
    DENY = "deny"


class ExecutionStatus(ContractEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ContractModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid",
        frozen=True,
        use_enum_values=True,
    )


def canonical_json_bytes(value: BaseModel | dict[str, JsonValue]) -> bytes:
    """Return deterministic JSON bytes suitable for hashes and message IDs."""

    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def payload_hash(value: BaseModel | dict[str, JsonValue]) -> str:
    return f"sha256:{hashlib.sha256(canonical_json_bytes(value)).hexdigest()}"


def content_hash(value: BaseModel | dict[str, JsonValue]) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def make_event_id(*parts: object) -> str:
    seed = "|".join(str(part) for part in parts)
    return f"evt_{hashlib.sha256(seed.encode('utf-8')).hexdigest()}"


def _reject_dense_payload_fields(value: JsonValue, path: str = "payload") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key.lower() in DENSE_PAYLOAD_FIELD_NAMES:
                raise ValueError(f"dense raw sensor payload is not allowed: {path}.{key}")
            _reject_dense_payload_fields(nested, f"{path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _reject_dense_payload_fields(nested, f"{path}[{index}]")


class ArtifactRef(ContractModel):
    schema_name: Literal["artifact_ref"] = "artifact_ref"
    schema_version: Literal[1] = SCHEMA_VERSION
    artifact_id: str = Field(min_length=1)
    artifact_kind: str = Field(min_length=1)
    uri: str = Field(min_length=1)
    digest: PayloadHash | None = None
    media_type: str | None = None
    size_bytes: NonNegativeInt | None = None
    created_at: datetime | None = None


class TelemetryObservation(ContractModel):
    name: str = Field(min_length=1)
    scope: str | None = None
    value: float
    labels: dict[str, str] = Field(default_factory=dict)
    observed_at: datetime


class TelemetryBatch(ContractModel):
    kind: Literal["metrics", "traces", "logs", "events"] = "metrics"
    observations: tuple[TelemetryObservation, ...] = ()


class SensorEnvelope(ContractModel):
    """Tracked HSP telemetry-envelope subset used by the refinery adapter."""

    schema_version: Literal["hsp.v1"] = HSP_SCHEMA_VERSION
    envelope_type: Literal["telemetry_batch"] = "telemetry_batch"
    tenant_id: str = Field(min_length=1)
    sensor_id: str = Field(min_length=1)
    environment_id: str = Field(min_length=1)
    sequence: NonNegativeInt
    observed_at: datetime
    trace_id: str | None = None
    compression: str | None = None
    telemetry_batch: TelemetryBatch


class ObserverHandoff(ContractModel):
    schema_version: Literal["hsp.observer_handoff.v1"] = HSP_HANDOFF_SCHEMA_VERSION
    input_kind: Literal["direct_hsp_envelope"] = "direct_hsp_envelope"
    translation_rule: Literal["direct_envelope_passthrough"] = "direct_envelope_passthrough"
    subject: str = Field(min_length=1)
    envelope_type: Literal["telemetry_batch"] = "telemetry_batch"
    tenant_id: str = Field(min_length=1)
    environment_id: str = Field(min_length=1)
    sensor_id: str = Field(min_length=1)
    sequence: NonNegativeInt
    envelope: SensorEnvelope

    @model_validator(mode="after")
    def require_matching_envelope_metadata(self) -> ObserverHandoff:
        expected = (
            self.envelope.envelope_type,
            self.envelope.tenant_id,
            self.envelope.environment_id,
            self.envelope.sensor_id,
            self.envelope.sequence,
        )
        actual = (
            self.envelope_type,
            self.tenant_id,
            self.environment_id,
            self.sensor_id,
            self.sequence,
        )
        if actual != expected:
            raise ValueError("observer handoff metadata must match its sensor envelope")
        return self


class Provenance(ContractModel):
    source_ref: str = Field(min_length=1)
    imported_from: str = Field(min_length=1)
    contract_version: Literal["observation.v1"] = OBSERVATION_SCHEMA_VERSION
    evidence_class: EvidenceClass
    artifact_refs: tuple[ArtifactRef, ...] = ()


class Observation(ContractModel):
    """Python mirror of Orion's tracked Observation.v1 boundary."""

    observation_id: str = Field(min_length=1)
    schema_version: Literal["observation.v1"] = OBSERVATION_SCHEMA_VERSION
    subject_type: Literal["observer"] = "observer"
    subject_ref: str = Field(min_length=1)
    world_id: str | None = None
    resource_id: str | None = None
    entity_id: str | None = None
    signal_class: str = Field(min_length=1)
    observed_at: datetime
    value: JsonValue
    confidence: Confidence
    provenance: Provenance
    observer_package: str = Field(min_length=1)
    observer_version: str = Field(min_length=1)
    input_ref: str = Field(min_length=1)

    @field_validator("value")
    @classmethod
    def reject_arbitrary_prose(cls, value: JsonValue) -> JsonValue:
        if isinstance(value, str):
            raise ValueError("observation value must be typed data, not arbitrary prose")
        return value

    @model_validator(mode="after")
    def require_subject_alignment(self) -> Observation:
        parts = self.subject_ref.split(".")
        if len(parts) != 8 or parts[0] != "hzn" or parts[3] != "observer" or parts[7] != "v1":
            raise ValueError("subject_ref must match hzn.<tenant>.<env>.observer.<domain>.<scope>.<signal>.v1")
        for token in (parts[1], parts[2], parts[4], parts[5], parts[6]):
            if SUBJECT_TOKEN_PATTERN.fullmatch(token) is None:
                raise ValueError(f"invalid Horizon subject token: {token!r}")
        if parts[6] != self.signal_class:
            raise ValueError("signal_class must match the Horizon subject signal token")
        return self


class EventEnvelope(ContractModel):
    """Compact event metadata; dense sensor artifacts remain out-of-band."""

    schema_name: Literal["refinery_event_envelope"] = "refinery_event_envelope"
    schema_version: Literal[1] = SCHEMA_VERSION
    event_id: EventId
    experiment_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_kind: SourceKind
    sim_time_ns: NonNegativeInt
    wall_time_ns: NonNegativeInt
    sequence: NonNegativeInt
    subject: str = Field(min_length=1)
    payload_schema_name: str = Field(min_length=1)
    payload_schema_version: str = Field(min_length=1)
    payload_hash: PayloadHash
    payload: dict[str, JsonValue]
    artifacts: tuple[ArtifactRef, ...] = ()

    @field_validator("payload")
    @classmethod
    def reject_dense_payloads(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        _reject_dense_payload_fields(value)
        return value

    @model_validator(mode="after")
    def require_payload_hash(self) -> EventEnvelope:
        if self.payload_hash != payload_hash(self.payload):
            raise ValueError("payload_hash must match canonical payload JSON")
        return self


class TypedOperation(ContractModel):
    operation_id: str = Field(min_length=1)
    interaction_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    mode: InteractionMode
    protocol: InteractionProtocol
    safety: SafetyClass
    idempotent: bool
    deterministic: Literal[True] = True
    capability_id: str | None = None
    contract_ref: str | None = None
    policy_action: str = Field(min_length=1)
    execution_class: ExecutionClass
    description: str | None = None


class TypedAssetInterface(ContractModel):
    """Refinery-owned physical-asset interface pending a canonical TypedWorld class."""

    schema_name: Literal["refinery_typed_asset_interface"] = "refinery_typed_asset_interface"
    schema_version: Literal[1] = SCHEMA_VERSION
    interface_id: str = Field(min_length=1)
    world_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    resource_id: str = Field(min_length=1)
    resource_type_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    provider: Literal["refinery_sim"] = "refinery_sim"
    resource_class: Literal["physical_asset"] = "physical_asset"
    labels: dict[str, str] = Field(default_factory=dict)
    operations: tuple[TypedOperation, ...]
    content_hash: ContentHash
    generated_at: datetime


class TypedAssetCatalog(ContractModel):
    schema_name: Literal["refinery_typed_asset_catalog"] = "refinery_typed_asset_catalog"
    schema_version: Literal[1] = SCHEMA_VERSION
    world_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    interface_count: NonNegativeInt
    operation_count: NonNegativeInt
    content_hash: ContentHash
    generated_at: datetime
    interfaces: tuple[TypedAssetInterface, ...]

    @model_validator(mode="after")
    def require_summary_counts(self) -> TypedAssetCatalog:
        if self.interface_count != len(self.interfaces):
            raise ValueError("interface_count must match interfaces")
        operation_count = sum(len(interface.operations) for interface in self.interfaces)
        if self.operation_count != operation_count:
            raise ValueError("operation_count must match interface operations")
        return self


class InterventionProposal(ContractModel):
    schema_name: Literal["intervention_proposal"] = "intervention_proposal"
    schema_version: Literal[1] = SCHEMA_VERSION
    proposal_id: str = Field(min_length=1)
    resource_id: str = Field(min_length=1)
    operation_id: str = Field(min_length=1)
    requested_by: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    expected_effects: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    risk_statement: str = Field(min_length=1)
    required_approvals: tuple[str, ...] = ()
    state: Literal["proposed"] = "proposed"
    created_at: datetime
    expires_at: datetime

    @model_validator(mode="after")
    def require_future_expiry(self) -> InterventionProposal:
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must be later than created_at")
        return self


class AuthorityDecision(ContractModel):
    schema_name: Literal["authority_decision"] = "authority_decision"
    schema_version: Literal[1] = SCHEMA_VERSION
    proposal_id: str = Field(min_length=1)
    decision: AuthorityDecisionValue
    actor_id: str = Field(min_length=1)
    actor_role: str = Field(min_length=1)
    reasons: tuple[str, ...] = ()
    decided_at: datetime


class ExecutionReceipt(ContractModel):
    schema_name: Literal["execution_receipt"] = "execution_receipt"
    schema_version: Literal[1] = SCHEMA_VERSION
    proposal_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    status: ExecutionStatus
    accepted_at: datetime
    completed_at: datetime | None = None
    readback_observation_id: str | None = None
    error: str | None = None

    @model_validator(mode="after")
    def require_status_consistency(self) -> ExecutionReceipt:
        if self.status == ExecutionStatus.SUCCEEDED.value and self.completed_at is None:
            raise ValueError("succeeded receipt requires completed_at")
        if self.status in {
            ExecutionStatus.REJECTED.value,
            ExecutionStatus.FAILED.value,
        } and not self.error:
            raise ValueError("rejected or failed receipt requires error")
        return self


SCHEMA_MODELS: tuple[type[BaseModel], ...] = (
    ArtifactRef,
    TelemetryObservation,
    TelemetryBatch,
    SensorEnvelope,
    ObserverHandoff,
    Provenance,
    Observation,
    EventEnvelope,
    TypedOperation,
    TypedAssetInterface,
    TypedAssetCatalog,
    InterventionProposal,
    AuthorityDecision,
    ExecutionReceipt,
)
