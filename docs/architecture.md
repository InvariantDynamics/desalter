# Architecture

## System boundary

This repository owns the simulated refinery, deterministic scenarios, synthetic
sensor output, artifact manifests, and refinery-domain contracts. It does not own
live telemetry ingestion, shared world-state persistence, authorization, flight
control, or industrial actuation.

```text
Simulation truth
  process state, faults, topology, deterministic time
        |
        v
Observation boundary
  noisy sensor values, confidence, provenance, artifact refs
        |
        v
HSP envelope -> Horizon Observation.v1 -> DKM observation/event projection
        |
        +--> Offline condition assessment fixture
             state | uncertainty | evidence | abstention
        |
        v
Refinery typed physical-asset interface
  observe | request inspection | propose guarded operation
        |
        +--> Read-only DCS operator plane
             coherent tags | alarms | historian | SOE | replay HMI
        |
        v
Local demo authority fixture + simulator-only executor
        |
        v
TypedWorld policy/approval and MIG transport remain external boundaries
```

## Source-of-truth rules

| State | Canonical owner |
|---|---|
| Simulator internals and injected fault truth | This repository |
| Accepted sensor envelope | HSP |
| Normalized observation and inference | Horizon observer path |
| Distributed entity, observation, task, and provenance state | DKM |
| Physical-asset semantics before platform conformance | This repository |
| Policy, approvals, and execution lineage | TypedWorld |
| External effect transport and idempotent invocation | MIG |
| Real equipment state | Industrial control system or device |

No downstream layer may silently read simulator internals as if they were field
observations. Ground truth carries the explicit `simulator_ground_truth` evidence
class and is reserved for evaluation.

## Analytical condition boundary

Phase 2A implements a local deterministic inference fixture, not a live Horizon
service. It consumes the verified operational and independent-inspection
observations through a versioned observer frame. Each assessment binds its input
frame, source observation IDs, model revision, validity window, confidence,
uncertainty, and allowed recommendation.

The engine may report `healthy` or `degrading`, or abstain as `unknown` because
evidence is missing, stale, contradictory, plausibly drifting, or unavailable
while the asset is stopped. It can recommend only `monitor` or
`request_inspection`. It cannot propose or execute an equipment operation.

Four deterministic replays exercise positive degradation and three negative
evidence conditions. Evaluation-only pump truth is read after inference solely
to score the unmodified degradation case. No hidden condition value enters an
input frame, assessment, DCS operator projection, or intervention proposal.
See [Condition assessment](condition-assessment.md).

## DCS operator boundary

The DCS slice is an adapter and presentation layer, not a second source of
process state. It consumes only a pump package that first passes offline
verification, selects the operational telemetry batch, and maps one complete
observation timestamp into one coherent tag scan. It never resamples the
physics model or reads `evaluation/ground_truth.parquet`.

Its alarm engine is deterministic and supports on-delay, deadband, equipment
state suppression, acknowledgement state, and return-to-normal state. The
current packaged replay has no acknowledgement control, process command, live
subscription, or network write. Governed intervention state is displayed from
proposal, authority, receipt, and readback records; it is not executed by the
console.

The operator plane is deliberately separate from HSP transport, Horizon
inference, DKM shared state, TypedWorld authority, MIG execution transport, and
any industrial DCS or safety system. See [DCS operator plane](dcs-operator-plane.md).

## Transport boundary

NATS is an optional adapter, not a simulator dependency. Compact events may carry
measurements, identities, hashes, confidence, and artifact references. Video,
LiDAR, point clouds, and Parquet datasets remain out-of-band.

When a publisher is added, it must use deterministic event IDs as
`Nats-Msg-Id`, a validated JetStream configuration, bounded queues, explicit
acknowledgements, and a dead-letter path. The current repository performs no
network writes.

## Control boundary

The initial interface exposes:

- `observe-state` as monitor-only;
- `request-inspection` as proposal-only;
- actuator updates as guarded proposals only.

The pump demo adds one atomic `switch-to-p102` operation. It is marked
`approval_required` and exists only on the duty/standby train; the individual
pumps do not expose start or stop controls. The operation requires evidence,
an allowed decision by the required role, an unexpired proposal, and an
available standby pump.

There is one in-process executor bounded to `provider=refinery_sim` and
`environment=simulation`. It performs no network writes, cannot target real
equipment, and applies only that atomic operation. Default execution still
stops at the proposal; a distinct CLI flag creates a simulated authority
decision. Canonical TypedWorld policy and MIG transport remain separate future
gates requiring their own contract freeze and safety review.

## First customer demo

The intended closed loop is:

1. A modeled asset degrades.
2. Noisy observations indicate a structural change.
3. Horizon updates condition and uncertainty.
4. The system proposes an evidence-seeking inspection.
5. A Quest or operator interface validates new evidence.
6. TypedWorld presents a governed intervention proposal.
7. The default run stops and waits for authority; an explicit demo flag may
   create a local simulated supervisor decision.
8. The simulator-only executor applies the approved atomic action.
9. Independent observations determine whether the intervention worked.

This path is implemented for P-101/P-102. Receipt success means the local
transition was applied; recovery is a separate claim supported by later noisy
readback. The demo never claims that the degraded P-101 condition was repaired.

## Offline verification boundary

The demo package includes the exact scenario configuration under the
evaluation-only namespace. The offline verifier checks:

- relative artifact paths and SHA-256 digests;
- typed observations, asset catalog, proposals, decision, and receipt;
- proposal evidence references and the approval-required atomic operation;
- the authority role, decision window, proposal, receipt, and readback chain;
- five independent observed readback inputs against the derived recovery
  aggregate and configured thresholds;
- absence of hidden condition fields from operational observations.

This proves deterministic package consistency, not source authenticity. The
summary digest must be recorded by an external trusted system before it can be
used as a tamper-evident attestation.
