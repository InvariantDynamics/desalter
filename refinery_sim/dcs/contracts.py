"""Typed contracts for the read-only DCS operator simulation layer."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import Field, model_validator

from ..integrations.contracts import ContentHash, ContractModel, PayloadHash


class DcsEnum(str, Enum):
    """Stable serialized string enum."""


class DcsTagKind(DcsEnum):
    PROCESS_VALUE = "process_value"
    SETPOINT = "setpoint"
    CONTROLLER_OUTPUT = "controller_output"
    MODE = "mode"
    STATUS = "status"
    CALCULATED = "calculated"


class DcsDataType(DcsEnum):
    FLOAT = "float"
    BOOLEAN = "boolean"
    STRING = "string"


class DcsTagQuality(DcsEnum):
    GOOD = "good"
    UNCERTAIN = "uncertain"
    BAD = "bad"


class DcsWritePolicy(DcsEnum):
    READ_ONLY = "read_only"
    PROPOSAL_ONLY = "proposal_only"
    SIMULATOR_INTERNAL = "simulator_internal"


class DcsAlarmDirection(DcsEnum):
    HIGH = "high"
    HIGH_HIGH = "high_high"
    LOW = "low"
    LOW_LOW = "low_low"


class DcsAlarmState(DcsEnum):
    NORMAL = "normal"
    ACTIVE_UNACKNOWLEDGED = "active_unacknowledged"
    ACTIVE_ACKNOWLEDGED = "active_acknowledged"
    RETURNED_UNACKNOWLEDGED = "returned_unacknowledged"
    SUPPRESSED = "suppressed"


class DcsAlarmTransition(DcsEnum):
    ACTIVATE = "activate"
    ACKNOWLEDGE = "acknowledge"
    RETURN = "return"
    CLEAR = "clear"
    SUPPRESS = "suppress"
    UNSUPPRESS = "unsuppress"


class DcsSequenceKind(DcsEnum):
    ALARM = "alarm"
    OBSERVATION = "observation"
    PROPOSAL = "proposal"
    AUTHORITY = "authority"
    EXECUTION = "execution"
    READBACK = "readback"


class DcsTagDefinition(ContractModel):
    schema_name: Literal["dcs_tag_definition"] = "dcs_tag_definition"
    schema_version: Literal[1] = 1
    tag_id: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    source_measurement: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    kind: DcsTagKind
    data_type: DcsDataType
    engineering_unit: str
    expected_min: float | None = None
    expected_max: float | None = None
    scan_period_s: float = Field(gt=0)
    write_policy: DcsWritePolicy = DcsWritePolicy.READ_ONLY
    historian_enabled: bool = True
    description: str = Field(min_length=1)
    labels: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_valid_range(self) -> DcsTagDefinition:
        if (
            self.expected_min is not None
            and self.expected_max is not None
            and self.expected_max <= self.expected_min
        ):
            raise ValueError("expected_max must be greater than expected_min")
        return self


class DcsTagCatalog(ContractModel):
    schema_name: Literal["dcs_tag_catalog"] = "dcs_tag_catalog"
    schema_version: Literal[1] = 1
    world_id: str = Field(min_length=1)
    environment: Literal["simulation"] = "simulation"
    generated_at: datetime
    tag_count: int = Field(ge=0)
    content_hash: ContentHash
    tags: tuple[DcsTagDefinition, ...]

    @model_validator(mode="after")
    def require_catalog_consistency(self) -> DcsTagCatalog:
        if self.tag_count != len(self.tags):
            raise ValueError("tag_count must match tags")
        tag_ids = [tag.tag_id for tag in self.tags]
        if len(tag_ids) != len(set(tag_ids)):
            raise ValueError("tag IDs must be unique")
        return self


class DcsTagSample(ContractModel):
    schema_name: Literal["dcs_tag_sample"] = "dcs_tag_sample"
    schema_version: Literal[1] = 1
    tag_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    value: float | bool | str
    quality: DcsTagQuality = DcsTagQuality.GOOD
    source_observation_id: str = Field(min_length=1)


class DcsTagSnapshot(ContractModel):
    schema_name: Literal["dcs_tag_snapshot"] = "dcs_tag_snapshot"
    schema_version: Literal[1] = 1
    snapshot_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    quality: DcsTagQuality = DcsTagQuality.GOOD
    values: tuple[DcsTagSample, ...]

    @model_validator(mode="after")
    def require_coherent_scan(self) -> DcsTagSnapshot:
        tag_ids = [sample.tag_id for sample in self.values]
        if len(tag_ids) != len(set(tag_ids)):
            raise ValueError("snapshot tag IDs must be unique")
        if any(sample.sequence != self.sequence for sample in self.values):
            raise ValueError("sample sequence must match snapshot sequence")
        if any(sample.observed_at != self.observed_at for sample in self.values):
            raise ValueError("sample timestamp must match snapshot timestamp")
        if any(sample.sim_time_s != self.sim_time_s for sample in self.values):
            raise ValueError("sample sim time must match snapshot sim time")
        return self


class DcsAlarmDefinition(ContractModel):
    schema_name: Literal["dcs_alarm_definition"] = "dcs_alarm_definition"
    schema_version: Literal[1] = 1
    alarm_id: str = Field(min_length=1)
    tag_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    direction: DcsAlarmDirection
    threshold: float
    priority: int = Field(ge=1, le=4)
    deadband: float = Field(default=0.0, ge=0)
    on_delay_s: float = Field(default=0.0, ge=0)
    enabled_when_tag_id: str | None = None
    enabled_when_value: bool = True
    operator_response: str = Field(min_length=1)


class DcsAlarmCatalog(ContractModel):
    schema_name: Literal["dcs_alarm_catalog"] = "dcs_alarm_catalog"
    schema_version: Literal[1] = 1
    generated_at: datetime
    alarm_count: int = Field(ge=0)
    content_hash: ContentHash
    alarms: tuple[DcsAlarmDefinition, ...]

    @model_validator(mode="after")
    def require_alarm_catalog_consistency(self) -> DcsAlarmCatalog:
        if self.alarm_count != len(self.alarms):
            raise ValueError("alarm_count must match alarms")
        alarm_ids = [alarm.alarm_id for alarm in self.alarms]
        if len(alarm_ids) != len(set(alarm_ids)):
            raise ValueError("alarm IDs must be unique")
        return self


class DcsAlarmEvent(ContractModel):
    schema_name: Literal["dcs_alarm_event"] = "dcs_alarm_event"
    schema_version: Literal[1] = 1
    event_id: str = Field(min_length=1)
    alarm_id: str = Field(min_length=1)
    tag_id: str = Field(min_length=1)
    source_snapshot_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    transition: DcsAlarmTransition
    from_state: DcsAlarmState
    to_state: DcsAlarmState
    value: float | bool | None = None
    threshold: float
    priority: int = Field(ge=1, le=4)
    message: str = Field(min_length=1)
    actor_id: str | None = None


class DcsSequenceEvent(ContractModel):
    schema_name: Literal["dcs_sequence_event"] = "dcs_sequence_event"
    schema_version: Literal[1] = 1
    event_id: str = Field(min_length=1)
    kind: DcsSequenceKind
    observed_at: datetime
    sim_time_s: float = Field(ge=0)
    source_id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    priority: int | None = Field(default=None, ge=1, le=4)
    references: tuple[str, ...] = ()


class DcsPackageManifest(ContractModel):
    schema_name: Literal["dcs_package_manifest"] = "dcs_package_manifest"
    schema_version: Literal[1] = 1
    package_id: str = Field(min_length=1)
    source_summary_digest: PayloadHash
    mode: Literal["proposal_only", "approved"]
    generated_at: datetime
    read_only_hmi: Literal[True] = True
    network_writes: Literal[0] = 0
    tag_count: int = Field(ge=0)
    snapshot_count: int = Field(ge=0)
    alarm_count: int = Field(ge=0)
    alarm_event_count: int = Field(ge=0)
    sequence_event_count: int = Field(ge=0)
    files: dict[str, PayloadHash]


DCS_SCHEMA_MODELS: tuple[type[ContractModel], ...] = (
    DcsTagDefinition,
    DcsTagCatalog,
    DcsTagSample,
    DcsTagSnapshot,
    DcsAlarmDefinition,
    DcsAlarmCatalog,
    DcsAlarmEvent,
    DcsSequenceEvent,
    DcsPackageManifest,
)
