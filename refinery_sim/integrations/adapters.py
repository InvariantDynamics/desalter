"""Pure adapters from refinery simulation state into stack-facing contracts."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import cast

from pydantic import JsonValue

from .contracts import (
    ArtifactRef,
    EventEnvelope,
    EvidenceClass,
    ExecutionClass,
    InteractionMode,
    InteractionProtocol,
    InterventionProposal,
    Observation,
    ObserverHandoff,
    Provenance,
    SafetyClass,
    SensorEnvelope,
    SourceKind,
    TelemetryBatch,
    TelemetryObservation,
    TypedAssetCatalog,
    TypedAssetInterface,
    TypedOperation,
    content_hash,
    make_event_id,
    payload_hash,
)

DKM_REFINERY_OBSERVATION_SUBJECT = "dkm.observation.refinery.v1.json"


def subject_token(value: str) -> str:
    """Normalize an identifier into a lowercase NATS/Horizon subject token."""

    token = re.sub(r"[^a-z0-9_-]+", "_", value.strip().lower()).strip("_")
    return token or "unknown"


def hsp_subject(tenant_id: str, sensor_id: str) -> str:
    return f"tenant.{subject_token(tenant_id)}.sensor.{subject_token(sensor_id)}.telemetry.batch"


def horizon_subject(
    tenant_id: str,
    environment_id: str,
    scope: str,
    signal_class: str,
) -> str:
    return ".".join(
        (
            "hzn",
            subject_token(tenant_id),
            subject_token(environment_id),
            "observer",
            "refinery",
            subject_token(scope),
            subject_token(signal_class),
            "v1",
        )
    )


def build_sensor_envelope(
    *,
    tenant_id: str,
    environment_id: str,
    sensor_id: str,
    sequence: int,
    observed_at: datetime,
    readings: Mapping[str, float],
    scope: str,
    labels: Mapping[str, str] | None = None,
) -> SensorEnvelope:
    """Build the HSP-facing telemetry envelope without publishing it."""

    observations = tuple(
        TelemetryObservation(
            name=name,
            scope=scope,
            value=value,
            labels=dict(labels or {}),
            observed_at=observed_at,
        )
        for name, value in sorted(readings.items())
    )
    return SensorEnvelope(
        tenant_id=tenant_id,
        sensor_id=sensor_id,
        environment_id=environment_id,
        sequence=sequence,
        observed_at=observed_at,
        telemetry_batch=TelemetryBatch(observations=observations),
    )


def build_observer_handoff(envelope: SensorEnvelope) -> ObserverHandoff:
    """Preserve the tracked HSP-to-Orion handoff rather than merging namespaces."""

    return ObserverHandoff(
        subject=hsp_subject(envelope.tenant_id, envelope.sensor_id),
        envelope_type=envelope.envelope_type,
        tenant_id=envelope.tenant_id,
        environment_id=envelope.environment_id,
        sensor_id=envelope.sensor_id,
        sequence=envelope.sequence,
        envelope=envelope,
    )


def build_horizon_observation(
    *,
    handoff: ObserverHandoff,
    telemetry: TelemetryObservation,
    world_id: str,
    resource_id: str,
    signal_class: str,
    confidence: float,
    evidence_class: EvidenceClass = EvidenceClass.OBSERVED,
    artifacts: Iterable[ArtifactRef] = (),
    observer_version: str = "0.1.0",
) -> Observation:
    """Translate one accepted HSP measurement into Orion Observation.v1."""

    subject_ref = horizon_subject(
        handoff.tenant_id,
        handoff.environment_id,
        telemetry.scope or handoff.sensor_id,
        signal_class,
    )
    observation_id = make_event_id(
        "observation.v1",
        handoff.tenant_id,
        handoff.sensor_id,
        handoff.sequence,
        telemetry.name,
        telemetry.observed_at.isoformat(),
    )
    return Observation(
        observation_id=observation_id,
        subject_ref=subject_ref,
        world_id=world_id,
        resource_id=resource_id,
        entity_id=resource_id,
        signal_class=subject_token(signal_class),
        observed_at=telemetry.observed_at,
        value={
            "measurement": telemetry.name,
            "value": telemetry.value,
            "labels": dict(telemetry.labels),
        },
        confidence=confidence,
        provenance=Provenance(
            source_ref=handoff.subject,
            imported_from=f"hsp://{handoff.sensor_id}/{handoff.sequence}",
            evidence_class=evidence_class,
            artifact_refs=tuple(artifacts),
        ),
        observer_package="refinery_sim.integrations",
        observer_version=observer_version,
        input_ref=f"{handoff.subject}#{handoff.sequence}:{telemetry.name}",
    )


def build_derived_observation(
    *,
    tenant_id: str,
    environment_id: str,
    scope: str,
    signal_class: str,
    world_id: str,
    resource_id: str,
    observed_at: datetime,
    value: Mapping[str, JsonValue],
    confidence: float,
    source_ref: str,
    input_refs: Iterable[str],
    observer_version: str = "0.1.0",
) -> Observation:
    """Build a derived observation whose inputs remain explicit and auditable."""

    typed_value = dict(value)
    ordered_inputs = tuple(sorted(input_refs))
    return Observation(
        observation_id=make_event_id(
            "observation.v1",
            resource_id,
            signal_class,
            observed_at.isoformat(),
            payload_hash(typed_value),
            *ordered_inputs,
        ),
        subject_ref=horizon_subject(
            tenant_id,
            environment_id,
            scope,
            signal_class,
        ),
        world_id=world_id,
        resource_id=resource_id,
        entity_id=resource_id,
        signal_class=subject_token(signal_class),
        observed_at=observed_at,
        value=typed_value,
        confidence=confidence,
        provenance=Provenance(
            source_ref=source_ref,
            imported_from="refinery_sim://derived-observation",
            evidence_class=EvidenceClass.DERIVED,
        ),
        observer_package="refinery_sim.integrations",
        observer_version=observer_version,
        input_ref=",".join(ordered_inputs),
    )


def build_event_envelope(
    *,
    observation: Observation,
    experiment_id: str,
    run_id: str,
    source_id: str,
    source_kind: SourceKind,
    sim_time_ns: int,
    wall_time_ns: int,
    sequence: int,
    subject: str = DKM_REFINERY_OBSERVATION_SUBJECT,
) -> EventEnvelope:
    """Wrap an observation in compact, deduplicatable event metadata."""

    payload = cast(dict[str, JsonValue], observation.model_dump(mode="json"))
    digest = payload_hash(payload)
    return EventEnvelope(
        event_id=make_event_id(experiment_id, run_id, sequence, digest),
        experiment_id=experiment_id,
        run_id=run_id,
        source_id=source_id,
        source_kind=source_kind,
        sim_time_ns=sim_time_ns,
        wall_time_ns=wall_time_ns,
        sequence=sequence,
        subject=subject,
        payload_schema_name="observation",
        payload_schema_version=observation.schema_version,
        payload_hash=digest,
        payload=payload,
        artifacts=observation.provenance.artifact_refs,
    )


def _operation_core(unit: object, resource_id: str) -> list[TypedOperation]:
    unit_name = str(getattr(unit, "name", type(unit).__name__))
    unit_type = subject_token(type(unit).__name__)
    operations = [
        TypedOperation(
            operation_id=f"{resource_id}.observe-state",
            interaction_id="observe-state",
            display_name="Observe state",
            mode=InteractionMode.OBSERVE,
            protocol=InteractionProtocol.NATS,
            safety=SafetyClass.SAFE,
            idempotent=True,
            capability_id="refinery.asset.observe",
            contract_ref="schema://refinery/observation.v1",
            policy_action=f"typed-interface.refinery.{unit_type}.observe-state",
            execution_class=ExecutionClass.MONITOR_ONLY,
            description=f"Observe typed state for {unit_name}.",
        ),
        TypedOperation(
            operation_id=f"{resource_id}.request-inspection",
            interaction_id="request-inspection",
            display_name="Request inspection",
            mode=InteractionMode.OBSERVE,
            protocol=InteractionProtocol.UI,
            safety=SafetyClass.SAFE,
            idempotent=False,
            capability_id="refinery.asset.inspection.propose",
            contract_ref="schema://refinery/intervention_proposal.v1",
            policy_action=f"typed-interface.refinery.{unit_type}.request-inspection",
            execution_class=ExecutionClass.PROPOSAL_ONLY,
            description="Create an evidence-seeking inspection proposal; never actuate equipment.",
        ),
    ]

    actuators = getattr(unit, "actuators", None)
    actuator_names = sorted(actuators().keys()) if callable(actuators) else []
    for actuator in actuator_names:
        actuator_token = subject_token(actuator.replace(".", "_"))
        operations.append(
            TypedOperation(
                operation_id=f"{resource_id}.propose-{actuator_token}",
                interaction_id=f"propose-{actuator_token}",
                display_name=f"Propose {actuator} update",
                mode=InteractionMode.CONTROL,
                protocol=InteractionProtocol.NATS,
                safety=SafetyClass.GUARDED,
                idempotent=True,
                capability_id="refinery.asset.actuator.propose",
                contract_ref="schema://refinery/intervention_proposal.v1",
                policy_action=f"typed-interface.refinery.{unit_type}.set-actuator",
                execution_class=ExecutionClass.PROPOSAL_ONLY,
                description="Produce a governed proposal; direct execution is outside this repository.",
            )
        )

    extra_specs = getattr(unit, "typed_operation_specs", None)
    if callable(extra_specs):
        for raw_spec in extra_specs():
            spec = dict(raw_spec)
            interaction_id = str(spec["interaction_id"])
            operation_id = str(spec.pop("operation_id", f"{resource_id}.{interaction_id}"))
            operations.append(
                TypedOperation(
                    operation_id=operation_id,
                    **spec,
                )
            )

    operation_ids = [operation.operation_id for operation in operations]
    if len(operation_ids) != len(set(operation_ids)):
        raise ValueError(f"duplicate typed operation IDs for {unit_name}")
    return operations


def build_typed_asset_interface(
    unit: object,
    *,
    world_id: str,
    version_id: str,
    environment: str,
    generated_at: datetime | None = None,
) -> TypedAssetInterface:
    """Describe one simulated unit without coercing it into an IT resource class."""

    generated_at = generated_at or datetime.now(UTC)
    unit_name = str(getattr(unit, "name", type(unit).__name__))
    unit_type = subject_token(type(unit).__name__)
    resource_id = f"asset://refinery/{subject_token(unit_name)}"
    operations = tuple(_operation_core(unit, resource_id))
    core: dict[str, JsonValue] = {
        "world_id": world_id,
        "version_id": version_id,
        "environment": environment,
        "resource_id": resource_id,
        "resource_type_id": f"refinery.{unit_type}",
        "display_name": unit_name,
        "provider": "refinery_sim",
        "resource_class": "physical_asset",
        "labels": {"simulated": "true", "unit_type": type(unit).__name__},
        "operations": [cast(JsonValue, operation.model_dump(mode="json")) for operation in operations],
    }
    return TypedAssetInterface(
        interface_id=f"refinery://{world_id}/{version_id}/{environment}/{subject_token(unit_name)}/interface",
        world_id=world_id,
        version_id=version_id,
        environment=environment,
        resource_id=resource_id,
        resource_type_id=f"refinery.{unit_type}",
        display_name=unit_name,
        labels={"simulated": "true", "unit_type": type(unit).__name__},
        operations=operations,
        content_hash=content_hash(core),
        generated_at=generated_at,
    )


def build_simulation_interfaces(
    simulation: object,
    *,
    world_id: str,
    version_id: str,
    environment: str,
    generated_at: datetime | None = None,
) -> tuple[TypedAssetInterface, ...]:
    units = getattr(simulation, "units", {})
    return tuple(
        build_typed_asset_interface(
            unit,
            world_id=world_id,
            version_id=version_id,
            environment=environment,
            generated_at=generated_at,
        )
        for _, unit in sorted(units.items())
    )


def build_simulation_catalog(
    simulation: object,
    *,
    world_id: str,
    version_id: str,
    environment: str,
    generated_at: datetime | None = None,
) -> TypedAssetCatalog:
    generated_at = generated_at or datetime.now(UTC)
    interfaces = build_simulation_interfaces(
        simulation,
        world_id=world_id,
        version_id=version_id,
        environment=environment,
        generated_at=generated_at,
    )
    hash_input = {
        "world_id": world_id,
        "version_id": version_id,
        "environment": environment,
        "interfaces": [
            cast(JsonValue, interface.model_dump(mode="json", exclude={"generated_at"}))
            for interface in interfaces
        ],
    }
    return TypedAssetCatalog(
        world_id=world_id,
        version_id=version_id,
        environment=environment,
        interface_count=len(interfaces),
        operation_count=sum(len(interface.operations) for interface in interfaces),
        content_hash=content_hash(hash_input),
        generated_at=generated_at,
        interfaces=interfaces,
    )


def propose_operation(
    *,
    interface: TypedAssetInterface,
    operation_id: str,
    requested_by: str,
    rationale: str,
    parameters: Mapping[str, JsonValue],
    risk_statement: str,
    required_approvals: Iterable[str],
    evidence_refs: Iterable[str] = (),
    expected_effects: Iterable[str] = (),
    created_at: datetime | None = None,
    ttl: timedelta = timedelta(minutes=5),
) -> InterventionProposal:
    """Create a short-lived proposal; this function cannot execute the operation."""

    matching = [operation for operation in interface.operations if operation.operation_id == operation_id]
    if not matching:
        raise ValueError(f"operation is not exposed by interface: {operation_id}")
    operation = matching[0]
    if operation.execution_class not in {
        ExecutionClass.PROPOSAL_ONLY.value,
        ExecutionClass.APPROVAL_REQUIRED.value,
    }:
        raise ValueError("operation is not proposal-capable")
    created_at = created_at or datetime.now(UTC)
    proposal_id = make_event_id(
        "proposal",
        interface.resource_id,
        operation_id,
        requested_by,
        created_at.isoformat(),
    )
    return InterventionProposal(
        proposal_id=proposal_id,
        resource_id=interface.resource_id,
        operation_id=operation_id,
        requested_by=requested_by,
        rationale=rationale,
        parameters=dict(parameters),
        expected_effects=tuple(expected_effects),
        evidence_refs=tuple(evidence_refs),
        risk_statement=risk_statement,
        required_approvals=tuple(required_approvals),
        created_at=created_at,
        expires_at=created_at + ttl,
    )
