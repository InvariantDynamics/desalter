# Desalter

Desalter is a simplified-dynamics petroleum refinery and petrochemical simulator
for synthetic data generation, world-model experiments, and governed
physical-world interface demonstrations.

The repository deliberately separates six concerns:

1. **Simulation truth** — deterministic process state and injected faults.
2. **Observed truth** — noisy telemetry and artifact-backed evidence.
3. **Shared world state** — HSP/Horizon/DKM-facing observations and provenance.
4. **Governed intent** — refinery-owned typed asset interfaces and short-lived
   proposals that cannot directly actuate equipment.
5. **Analytical condition** — evidence-linked condition, confidence,
   uncertainty, and explicit abstention without hidden-truth input.
6. **Operator presentation** — deterministic DCS tags, alarms, history, and a
   read-only pump-train console derived from operational observations.

It is a research and demonstration substrate, not a rigorous process-design
model, safety system, or live industrial controller.

## Current vertical slices

```text
scenario YAML
  -> lumped refinery dynamics
  -> noisy sensors + fault labels + Parquet artifacts
  -> HSP sensor envelope
  -> Horizon Observation.v1
  -> compact DKM-addressed event metadata
  -> refinery-owned typed physical-asset catalog
  -> observation or intervention proposal only
```

The simulation engine does not require NATS, TypedWorld, Horizon, DKM, or MIG.
Those systems remain explicit adapters and external ownership boundaries.

The first closed-loop demonstration adds a named, flow-conserving pump train:

```text
P-101 hidden degradation
  -> noisy temperature + vibration evidence
  -> independent thermal/visual inspection
  -> evidence-linked atomic P-102 switchover proposal
  -> explicit simulator-only authority decision
  -> P-102 duty transfer
  -> later independent recovery readback
```

The normal demo stops at the proposal. A separate CLI flag is required to
create a simulated supervisor decision and apply the action locally. Neither
path publishes messages or connects to industrial equipment.

The DCS slice adds an operator-facing replay without changing that boundary:

```text
verified operational observations
  -> coherent 30-second tag scans
  -> delayed/deadbanded/suppressed alarms
  -> historian + sequence of events
  -> read-only pump graphic, faceplates, trends, and proposal state
```

It does not sample hidden simulator truth, expose start/stop commands, implement
OPC UA or Modbus, or bridge to a PLC/DCS network.

The first analytical slice evaluates the same incident through one explicit
operations-and-maintenance observer frame. It produces condition, confidence,
uncertainty, evidence lineage, and abstention across four deterministic cases:
observed degradation, single-sensor drift, stale telemetry, and conflicting
inspection evidence. Simulator truth is used only by the offline scorer.

## Quick start

Python 3.11+ and [uv](https://docs.astral.sh/uv/) are recommended.

A rigorous NeqSim-backed thermodynamic provider is optional and needs Java 17+:
`uv sync --extra neqsim` (see [thermodynamic seam](docs/thermo-seam.md)). The
default simulator is pure Python.

```bash
uv sync --extra dev
uv run python -m desalter list-units
uv run python -m desalter validate-config desalter/scenarios/normal_72h.yaml
uv run python -m desalter run \
  --scenario desalter/scenarios/normal_72h.yaml \
  --duration 600 \
  --out runs/smoke
uv run python -m desalter export-world \
  --scenario desalter/scenarios/normal_72h.yaml \
  --out outputs/refinery-world.json

# Fail-safe path: produces evidence and a proposal, then stops.
uv run python -m desalter run-pump-demo --out runs/pump-proposal

# Explicit local approval: executes only against the in-process simulator.
uv run python -m desalter run-pump-demo \
  --out runs/pump-approved \
  --approve-simulated-switchover

# Verify hashes, typed artifacts, evidence lineage, authority, and readback.
uv run python -m desalter verify-pump-demo \
  --run-dir runs/pump-approved \
  --report runs/pump-approved/verification-report.json

# Build a self-contained read-only DCS replay from the verified run.
uv run python -m desalter build-dcs-demo \
  --run-dir runs/pump-approved \
  --out runs/pump-dcs

# Build four evidence-aware condition and abstention replays.
uv run python -m desalter build-condition-demo \
  --run-dir runs/pump-approved \
  --out runs/pump-condition
```

`make demo` performs the approved local run and offline verification together.
`make condition-demo` adds the analytical replay, and `make dcs-demo` also
builds the operator package with the assessment overlay. Open
`runs/pump-dcs/operator-console.html` in a browser; it has no server or network
dependency.

Run the complete repository validation with:

```bash
make validate
```

## Simulated systems

| Area | Units |
|---|---|
| Crude distillation | CDU with integrated VDU and furnace dynamics |
| Conversion | FCC, hydrocracker, delayed coker |
| Treating and reforming | Naphtha/diesel hydrotreaters, reformer, sulfur recovery |
| Petrochemicals | Steam cracker, aromatics complex, PE/PP polymerization |
| Infrastructure | Flow splitters, hydrogen distribution, fuel-gas header, PID loops, valve actuators |
| Rotating equipment demo | Explicit P-101 duty/P-102 standby pump train with degradation and governed transfer |
| Assay-resolution CDU | `AssayCDU`: pseudo-component feeds, smooth TBP cut drawing, equilibrium flash state |

The models use explicit-Euler, lumped first-order dynamics with steady-state
yield maps. Recycles use a one-step lag. They are intentionally lightweight and
do not implement full thermodynamics or phase equilibria.

## Dataset outputs

Each run writes:

| File | Purpose |
|---|---|
| `sensors.parquet` | Long-format sensor, actuator, and setpoint samples |
| `compositions.parquet` | Stream pseudo-component mass fractions |
| `faults.csv` | Injected and cleared fault windows |
| `fault_labels.parquet` | Per-sample active-fault ground truth |
| `meta.json` | Run configuration, tag dictionary, ranges, and versions |

Dense data remains in these artifacts. Integration event envelopes carry only
typed metadata, hashes, provenance, and artifact references.

The pump demo writes operational `observations.jsonl`, a typed asset catalog,
inspection and switchover proposals, and—only after explicit approval—an
authority decision and execution receipt. Hidden wear, seal damage, cavitation
truth, and the reproducibility configuration are isolated under `evaluation/`
and never included in operational observations.

`verify-pump-demo` checks artifact hashes, Pydantic contracts, proposal evidence
references, catalog operations, authority and receipt lineage, the five
independent observed inputs to readback, configured recovery thresholds, and
truth separation. Its report establishes internal consistency only. The
reported summary digest needs an external trust anchor to establish
authenticity.

The DCS build writes a deterministic tag and alarm catalog, coherent tag-scan
JSONL, a long-format Parquet historian, alarm and sequence-of-events JSONL,
operator data, a self-contained HTML console, and a SHA-256 manifest. The DCS
package is presentation and replay only; all process-write paths remain absent.

The condition build writes the observer-frame contract, four case definitions,
320 input frames and assessments, an offline evaluation report, and a hash-bound
manifest. The three negative cases must abstain for the configured reason. A
stopped P-101 remains `unknown`; low stopped-equipment vibration is never
presented as evidence that the asset was repaired.

## Fault library

The bundled campaign exercises eight fault types: fouling, pump trip, valve
stiction, sensor drift, sensor bias, feed change, catalyst decay, and utility
loss. Ground-truth labels are never presented as ordinary operational
observations.

## Integration contracts

The checked-in JSON Schemas under `schemas/` are generated from frozen Pydantic
models:

```bash
make contracts
uv run python -m desalter export-contracts --out schemas --check
```

The integration surface includes:

- HSP telemetry envelopes and observer handoffs;
- Horizon-compatible `Observation.v1` records with confidence and provenance;
- deterministic compact event envelopes and out-of-band artifact references;
- refinery-owned `physical_asset` interfaces;
- proposal, authority-decision, and execution-receipt records;
- DCS tag, snapshot, alarm, sequence-event, and package-manifest records;
- observer-frame, condition-input, assessment, abstention, evaluation, and
  analytical-package records.

Pump-train intervention proposals also carry explicit evidence references.
Only the atomic train-level transfer is approval-required; P-101/P-102 do not
expose independent start or stop controls.

The physical-asset catalog is intentionally refinery-owned. TypedWorld's
current resource taxonomy is IT-centric, so the adapter does not misclassify a
pump or process unit as an application, data store, or control plane.

## Repository layout

```text
desalter/
  core/           simulation engine and process primitives
  units/          process-unit models
  control/        PID and valve dynamics
  thermo/         crude assay characterization and optional thermodynamic providers
  faults/         fault definitions and scheduler
  datalogger/     Parquet/CSV/metadata output
  scenarios/      validated scenario definitions
  integrations/   side-effect-free stack contracts and adapters
  demos/          bounded closed-loop workflows and simulator-only execution
  analytics/      observer frames, condition rules, abstention, and replay scoring
  dcs/            read-only tags, alarms, historian adapter, and operator console
schemas/          generated JSON Schemas
sample_data/      bundled normal and fault-campaign datasets
tests/            unit, integration, regression, and contract tests
docs/             architecture, reuse ledger, provenance, and roadmap
```

See the [documentation index](docs/README.md) and
[demo runbook](docs/demo-runbook.md) for the operating workflow. The
[architecture](docs/architecture.md), [cross-stack reuse](docs/cross-stack-reuse.md),
[DCS operator-plane contract](docs/dcs-operator-plane.md), and
[condition-assessment contract](docs/condition-assessment.md), and [source
provenance](docs/source-provenance.md) record the governing boundaries and sources.
