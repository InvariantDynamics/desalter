"""Dynamics and contract tests for the explicit P-101/P-102 pump train."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from refinery_sim.core.stream import Stream
from refinery_sim.integrations.adapters import build_simulation_catalog, propose_operation
from refinery_sim.integrations.contracts import (
    AuthorityDecision,
    AuthorityDecisionValue,
    ExecutionStatus,
)
from refinery_sim.demos.pump_incident import SimulatorPumpExecutor
from refinery_sim.units.pump_train import DutyStandbyPumpTrain

NOW = datetime(2026, 8, 5, 18, 0, tzinfo=UTC)


def build_train(seed: int = 4101) -> DutyStandbyPumpTrain:
    train = DutyStandbyPumpTrain(
        "PUMP-TRAIN-01",
        {
            "seed": seed,
            "rated_flow_kg_s": 100.0,
            "rated_head_kpa": 620.0,
            "wear_rate_per_hour": 0.9,
            "seal_damage_rate_per_hour": 0.3,
        },
    )
    train.register_io(
        {
            "feed": Stream(
                flow=100.0,
                T=310.0,
                P=250.0,
                comp={"NAPHTHA": 1.0},
            )
        },
        {port: Stream() for port in train.PORTS},
    )
    return train


def catalog_for(train: DutyStandbyPumpTrain):
    world = SimpleNamespace(
        units={
            "P-101": train.asset_view("P-101"),
            "P-102": train.asset_view("P-102"),
            train.name: train,
        }
    )
    return build_simulation_catalog(
        world,
        world_id="refinery-pump-demo",
        version_id="v0.1",
        environment="simulation",
        generated_at=NOW,
    )


def proposal_for(train: DutyStandbyPumpTrain, *, evidence: bool = True):
    catalog = catalog_for(train)
    interface = next(
        item for item in catalog.interfaces if item.resource_id == "asset://refinery/pump-train-01"
    )
    operation = next(
        item for item in interface.operations if item.interaction_id == "switch-to-p102"
    )
    proposal = propose_operation(
        interface=interface,
        operation_id=operation.operation_id,
        requested_by="test-agent",
        rationale="Corroborated P-101 condition evidence.",
        parameters={"from_asset_id": "P-101", "target_asset_id": "P-102"},
        risk_statement="Simulator flow may be interrupted.",
        required_approvals=("refinery-shift-supervisor",),
        evidence_refs=("observation://p101/condition",) if evidence else (),
        created_at=NOW,
        ttl=timedelta(minutes=5),
    )
    return interface, proposal


def decision_for(proposal, *, allow: bool = True, role: str = "refinery-shift-supervisor"):
    return AuthorityDecision(
        proposal_id=proposal.proposal_id,
        decision=AuthorityDecisionValue.ALLOW if allow else AuthorityDecisionValue.DENY,
        actor_id="operator-1",
        actor_role=role,
        reasons=("test decision",),
        decided_at=NOW + timedelta(seconds=10),
    )


def test_pump_train_conserves_flow_and_keeps_truth_out_of_sensors() -> None:
    train = build_train()
    train.set_degradation_active(True)
    for index in range(180):
        train.step(10.0, index * 10.0)
    assert sum(stream.flow for stream in train.outputs.values()) == pytest.approx(
        train.feed().flow,
        abs=1e-9,
    )
    sensors = train.sensors()
    assert not {"bearing_wear", "seal_damage", "cavitation"} & set(sensors)
    truth = train.ground_truth_records(1800.0)
    assert truth[0]["bearing_wear"] > 0.12
    assert sum(pump.running for pump in train.pumps.values()) == 1


def test_pump_train_trace_is_deterministic_with_explicit_seed() -> None:
    first = build_train()
    second = build_train()
    first.set_degradation_active(True)
    second.set_degradation_active(True)
    first_trace = []
    second_trace = []
    for index in range(30):
        for train, trace in ((first, first_trace), (second, second_trace)):
            train.step(10.0, index * 10.0)
            if (index + 1) % 3 == 0:
                trace.append((train.sensors(), train.ground_truth_records((index + 1) * 10.0)))
    assert first_trace == second_trace


def test_typed_interface_exposes_only_atomic_approval_required_transfer() -> None:
    catalog = catalog_for(build_train())
    train_interface = next(
        item for item in catalog.interfaces if item.resource_id == "asset://refinery/pump-train-01"
    )
    switch = [
        operation
        for operation in train_interface.operations
        if operation.interaction_id == "switch-to-p102"
    ]
    assert len(switch) == 1
    assert switch[0].execution_class == "approval_required"
    pump_interfaces = [
        item for item in catalog.interfaces if item.resource_id in {
            "asset://refinery/p-101", "asset://refinery/p-102"
        }
    ]
    assert all(not any(op.mode == "control" for op in item.operations) for item in pump_interfaces)


@pytest.mark.parametrize(
    ("mutation", "expected_error"),
    [
        ("denied", "did not allow"),
        ("wrong_role", "authority role"),
        ("expired", "validity window"),
        ("missing_evidence", "evidence references"),
        ("backup_unavailable", "available standby"),
    ],
)
def test_executor_governance_rejections_leave_pump_state_unchanged(
    mutation: str,
    expected_error: str,
) -> None:
    train = build_train()
    interface, proposal = proposal_for(train, evidence=mutation != "missing_evidence")
    decision = decision_for(
        proposal,
        allow=mutation != "denied",
        role="viewer" if mutation == "wrong_role" else "refinery-shift-supervisor",
    )
    accepted_at = decision.decided_at
    if mutation == "expired":
        decision = decision.model_copy(
            update={"decided_at": proposal.expires_at + timedelta(seconds=1)}
        )
        accepted_at = decision.decided_at
    if mutation == "backup_unavailable":
        train.pumps["P-102"].available = False
    before = {
        asset_id: (pump.running, pump.available)
        for asset_id, pump in train.pumps.items()
    }
    receipt = SimulatorPumpExecutor(train, interface).execute(
        proposal=proposal,
        decision=decision,
        idempotency_key="test-key",
        accepted_at=accepted_at,
    )
    after = {
        asset_id: (pump.running, pump.available)
        for asset_id, pump in train.pumps.items()
    }
    assert receipt.status == ExecutionStatus.REJECTED.value
    assert expected_error in receipt.error
    assert after == before


def test_executor_applies_exactly_once_after_valid_approval() -> None:
    train = build_train()
    interface, proposal = proposal_for(train)
    decision = decision_for(proposal)
    executor = SimulatorPumpExecutor(train, interface)
    first = executor.execute(
        proposal=proposal,
        decision=decision,
        idempotency_key="transfer-1",
        accepted_at=decision.decided_at,
    )
    second = executor.execute(
        proposal=proposal,
        decision=decision,
        idempotency_key="transfer-1",
        accepted_at=decision.decided_at,
    )
    assert first == second
    assert first.status == ExecutionStatus.SUCCEEDED.value
    assert not train.pumps["P-101"].running
    assert train.pumps["P-102"].running
    assert sum(pump.running for pump in train.pumps.values()) == 1


@pytest.mark.parametrize(
    ("field", "value", "expected_error"),
    [
        ("resource_id", "asset://refinery/other-train", "proposal resource"),
        ("operation_id", "asset://refinery/pump-train-01.start-p102", "proposal operation"),
    ],
)
def test_executor_rejects_wrong_proposal_target_without_mutation(
    field: str,
    value: str,
    expected_error: str,
) -> None:
    train = build_train()
    interface, proposal = proposal_for(train)
    proposal = proposal.model_copy(update={field: value})
    decision = decision_for(proposal)
    receipt = SimulatorPumpExecutor(train, interface).execute(
        proposal=proposal,
        decision=decision,
        idempotency_key="wrong-target",
        accepted_at=decision.decided_at,
    )
    assert receipt.status == ExecutionStatus.REJECTED.value
    assert expected_error in receipt.error
    assert train.pumps["P-101"].running
    assert not train.pumps["P-102"].running


def test_executor_rejects_idempotency_key_reuse_for_another_proposal() -> None:
    train = build_train()
    interface, proposal = proposal_for(train)
    decision = decision_for(proposal)
    executor = SimulatorPumpExecutor(train, interface)
    accepted = executor.execute(
        proposal=proposal,
        decision=decision,
        idempotency_key="shared-key",
        accepted_at=decision.decided_at,
    )
    other = proposal.model_copy(update={"proposal_id": f"{proposal.proposal_id}-other"})
    other_decision = decision.model_copy(update={"proposal_id": other.proposal_id})
    rejected = executor.execute(
        proposal=other,
        decision=other_decision,
        idempotency_key="shared-key",
        accepted_at=other_decision.decided_at,
    )
    assert accepted.status == ExecutionStatus.SUCCEEDED.value
    assert rejected.status == ExecutionStatus.REJECTED.value
    assert "already bound" in rejected.error
    assert sum(pump.running for pump in train.pumps.values()) == 1
