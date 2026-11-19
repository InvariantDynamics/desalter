# Evidence-Aware Condition Assessment

## Purpose

Phase 2A turns verified pump observations into a bounded analytical read model:

> What condition is P-101 in, what evidence supports that assessment, how
> uncertain is it, and when must the system abstain?

This is a deterministic local fixture for contract and product demonstration.
It is not a live Horizon deployment, trained predictive-maintenance model,
Structural Observability implementation, certification surface, or process
controller.

## Observer frame

`refinery.p101.condition_fusion.v1` freezes:

- the P-101 condition query;
- operations and independent-maintenance observer roles;
- bearing temperature, vibration, and run status as required signals;
- independent thermal delta and abnormal-motion score as corroborating signals;
- a 60-second evidence-freshness limit;
- `monitor` and `request_inspection` as the only recommendations;
- `refinery.condition_rules.v1` as the deterministic model revision.

Every assessment records the observer frame, input frame, source observations,
model revision, validity window, condition, confidence, uncertainty,
recommendation, missing/conflicting signals, and abstention reason.

## Decision behavior

| Evidence state | Assessment |
|---|---|
| Temperature and vibration below thresholds | `healthy`; monitor. |
| Temperature and vibration jointly elevated | `degrading`; request inspection. |
| Elevated signals corroborated by independent inspection | `degrading` with higher confidence; monitor pending external governed workflow. |
| Vibration elevated without thermal support | `unknown`; suspected sensor drift; request inspection. |
| Required signal older than the frame freshness limit | `unknown`; stale evidence; monitor. |
| Operational and independent inspection evidence disagree | `unknown`; conflicting evidence; request inspection. |
| P-101 is stopped | `unknown`; condition is not observable while stopped. |

The stopped state is important: falling vibration and temperature after the
P-102 transfer do not establish that P-101 was repaired.

## Four replay cases

1. `observed_degradation` replays verified observations without analytical
   transformation.
2. `single_sensor_drift` holds observed temperature at a healthy baseline,
   applies a deterministic vibration-only ramp, and removes independent
   inspection.
3. `telemetry_gap` removes vibration beginning 150 seconds before evaluation.
4. `conflicting_evidence` retains elevated operational signals but applies
   explicitly labeled non-confirming inspection values.

Each transformed measurement retains the input observation ID and names its
fixture rule. Fixture values are analytical controls, not claims about field
behavior.

## Truth and scoring boundary

Inference consumes only operational or independent-inspection observations and
their declared fixture transformations. The evaluation-only ground-truth
Parquet artifact is opened after assessments are complete. It scores only the
unmodified degradation case and contributes a digest and Boolean alignment
result—not condition values—to the report.

The other three cases are scored against their predeclared abstention contract.
The operator-data projection excludes the evaluation report and its truth
artifact digest.

## Build

```bash
uv run python -m refinery_sim build-condition-demo \
  --run-dir runs/pump-approved \
  --out runs/pump-condition
```

The package must report four cases, 320 assessments, four passing evaluations,
`read_only: true`, `network_writes: 0`, and `process_writes: 0`.

## Deferred gates

The next analytical integration requires a clean, canonical, commit-pinned
Structural Observability contract. Live Horizon inference, DKM MeshFrame,
information-gain planning, model training, external message transport, Quest
interaction, and every process-write path remain outside Phase 2A.
