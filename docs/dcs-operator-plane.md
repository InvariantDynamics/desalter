# DCS Operator Plane

## Purpose and boundary

This slice simulates the operator-facing organization of a distributed control
system without pretending to be an industrial controller. It turns the verified
P-101/P-102 operational observation stream into deterministic tags, alarms,
history, sequence-of-events records, and a self-contained read-only console.

The governing invariant is:

> The operator plane may display and replay evidence and governed intent; it
> cannot modify the simulator, active proposal, authority decision, or process.

There is no OPC UA or Modbus server, PLC protocol adapter, live DCS connection,
alarm acknowledgement persistence, process command, or network write. The
console's buttons navigate replay time only.

## Data path

```text
verified pump-demo package
  -> operational Observation.v1 records only
  -> complete timestamp grouping
  -> 17 stable read-only tag samples per scan
  -> deterministic alarm lifecycle
  -> historian + alarm journal + sequence of events
  -> embedded operator-data projection
  -> static replay console
```

The source package must pass hash, schema, evidence-lineage, authority, and
truth-separation verification before adaptation. Each tag sample retains its
source observation ID. An incomplete timestamp is rejected rather than filled
from simulator internals. The adapter never reads evaluation ground truth.

## Tag surface

P-101 and P-102 each expose bearing temperature, bearing vibration, discharge
flow, discharge pressure, seal leakage, hydraulic-efficiency estimate, running
status, and availability status. The train exposes downstream process flow.
All 17 tags declare their engineering unit, expected range, scan period,
measurement source, and `read_only` write policy.

This is deliberately smaller than a production tag database. Controller modes,
setpoints, outputs, permissives, trips, bypass state, quality propagation, and
control-module internals require an explicit simulation and validation design
before they are added.

## Alarm model

The current pump alarm catalog contains:

| Alarm | Priority | Lifecycle behavior |
|---|---:|---|
| P-101 bearing temperature high | 2 | 60 s on-delay, 2 K deadband, suppressed when stopped. |
| P-101 bearing vibration high | 1 | 60 s on-delay, 0.25 mm/s deadband, suppressed when stopped. |
| Pump-train process flow low | 1 | 30 s on-delay and 2 kg/s deadband. |
| P-102 discharge pressure low | 1 | 30 s on-delay, 10 kPa deadband, suppressed when stopped. |
| P-102 bearing vibration high | 2 | 30 s on-delay, 0.25 mm/s deadband, suppressed when stopped. |

The state machine distinguishes normal, active-unacknowledged,
active-acknowledged, returned-unacknowledged, and suppressed states. The engine
implements acknowledgement semantics for contract testing, but the packaged
read-only console intentionally exposes no acknowledgement action.

## Operator artifacts

The build command produces:

- tag and alarm catalogs as typed JSON;
- coherent tag snapshots and alarm transitions as JSONL;
- a long-format Parquet historian;
- a unified event chronology covering alarms, degradation evidence, proposals,
  authority, simulator-only execution, and independent readback;
- a browser data projection and self-contained HTML replay console;
- a manifest binding every operator artifact to the verified source digest.

The console is designed as a dense operator workspace: persistent alarm banner,
pump-train process view, equipment faceplates, small-multiple trends, governed
switchover state, evidence-aware condition and abstention timeline, event
chronology, and deterministic replay timeline. The condition case controls
switch among offline fixtures and never affect the simulator. It is a
training and customer-demonstration view, not an ISA-certified HMI or safety
interface.

## Build and inspect

```bash
uv run python -m refinery_sim build-dcs-demo \
  --run-dir runs/pump-approved \
  --out runs/pump-dcs

open runs/pump-dcs/operator-console.html
```

For the complete approved demo, offline verification, and DCS build:

```bash
make dcs-demo
```

The manifest must report `read_only_hmi: true` and `network_writes: 0`. A future
protocol bridge is a separate project gate and must preserve typed quality,
timestamps, permissions, audit history, fail-safe behavior, and a hard boundary
between proposals and process writes.
