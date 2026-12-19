# Roadmap

## Phase 0 — imported baseline and contract boundary

- Full-refinery simplified dynamics and fault campaign.
- Reproducible datasets and baseline tests.
- HSP/Horizon/DKM observation path contracts.
- Refinery-owned typed physical-asset catalog.
- Proposal-only interaction semantics.

## Phase 1 — closed-loop pump incident (implemented)

- Add explicit P-101 and backup P-102 dynamics, bearing wear, vibration,
  temperature, leakage, flow efficiency, and switchover constraints.
- Separate hidden ground truth from noisy operational observations.
- Produce the degradation -> inspection -> governed proposal -> simulated
  intervention -> read-back scenario.
- Add deterministic fixtures and quantitative success criteria.

Acceptance now covered in tests:

- one flow-conserving P-101/P-102 train with exactly one duty pump;
- deterministic truth, observations, event IDs, and artifact hashes for a seed;
- hidden condition truth excluded from operational observations;
- missing evidence, denial, wrong authority, expiry, or unavailable backup
  leaves pump state unchanged;
- approved execution is atomic and idempotent inside the simulator;
- later observed readback checks pump state, process flow, discharge pressure,
  and P-102 vibration without claiming that P-101 was repaired.
- offline verification binds artifact hashes, typed evidence lineage, authority,
  readback measurements, and thresholds to the packaged scenario configuration.

## Phase 1.5 — read-only DCS operator plane (implemented)

- Map verified operational pump observations into a deterministic 17-tag
  catalog and coherent 30-second scans without reading hidden truth.
- Evaluate five process alarms with priorities, delay, deadband, equipment-state
  suppression, acknowledgement semantics, and return state.
- Persist tag history, alarm events, and a unified sequence of events.
- Present the pump train, faceplates, alarm banner, trends, and governed proposal
  state in a self-contained read-only replay console.
- Bind the operator artifacts to their verified source summary with SHA-256
  hashes and explicit `network_writes=0` / `read_only_hmi=true` claims.

Deferred gates: live subscriptions, OPC UA, Modbus, PLC/DCS integration,
operator authentication, alarm acknowledgement persistence, and every process
write or command path.

## Phase 2A — evidence-aware condition assessment (implemented)

- Freeze one P-101 operations-and-maintenance observer frame with an explicit
  query, required and corroborating signals, freshness, allowed
  recommendations, and model revision.
- Produce evidence-linked condition, confidence, uncertainty, validity, and
  abstention without using simulator truth as inference input.
- Replay observed degradation, single-sensor drift, telemetry loss, and
  conflicting independent evidence.
- Preserve source-observation lineage through every direct and synthetic fixture
  measurement; label every fixture transform.
- Score the cases offline, using hidden condition truth only for the unmodified
  degradation case and serializing no hidden condition values.
- Add the assessment timeline and case selector to the read-only DCS console.

Acceptance now covered in tests:

- observed degradation is identified before the inspection point;
- drift, stale telemetry, and conflicting evidence produce the expected
  abstention reason;
- stopped-equipment readings never imply P-101 repair;
- all 320 assessments are deterministic, evidence-linked, and write-free;
- the four-case analytical package is hash-bound to the verified pump run.

## Phase 2B — external analytical adapters

- Add commit-pinned Structural Observability input/output adapters.
- Add canonical Horizon adapter/conformance fixtures around the local
  assessment contract.
- Select a DKM spatial contract authority before implementing MeshFrame export.
- Add replay comparison and information-gain metrics.

## Phase 2C — rigorous fidelity track (in progress)

Goal: make Desalter the most advanced open-source refinery simulator by
composing a rigorous thermodynamic kernel with the existing deterministic
operations and evidence layers, rather than reimplementing one.

- [x] Thermo seam: `ThermoProvider` protocol with an ideal Raoult's law
  implementation; crude assay model (TBP, API, sulfur, H2S) mapped onto the
  slate.
- [x] Optional NeqSim provider (SRK, TBP-fraction characterization) behind
  `--extra neqsim`; Java 17+ is required only for that extra.
- [x] Assay-driven pseudo-component generation (N equal-mass cuts, constant
  Watson K gravity, Riazi-Daubert MW) with a name-keyed property registry for
  the rigorous path.
- [x] Contaminant vector (absolute kg/s per contaminant, additive on mixing)
  on `Stream`; assay feeds derive total sulfur. Per-cut unit partitioning
  arrives with the rigorous CDU.
- [x] Provider enthalpy: `ThermoProperties.h` (kJ/kg); ideal-liquid sensible
  enthalpy in the ideal provider, NeqSim enthalpy in the rigorous provider.
  Reference states differ by design; only same-provider differences are
  meaningful.
- [x] Unit-level energy accounting: implied furnace/cooler duties per unit,
  exact closure identity with explicit stream-lag and mixing-defect terms,
  0.1% closure gate on the settled reference config.
- [~] Rigorous CDU/VDU: `AssayCDU` delivered — assay-resolution erf cut
  drawing (passes both oracle fixtures exactly), equilibrium flash state,
  opt-in equilibrium VDU routing, oracle harness in CI, and a recorded
  DWSIM 11 fixture (duty + flash fractions) regenerated via pythonnet.
  Remaining: characterization alignment and a recorded rigorous-column
  fixture with side draws.
- [x] Equilibrium heater duty basis: `heater_duty_kw` includes the heat of
  vaporization; agrees with the recorded DWSIM furnace duty within 6%
  (ideal 9.0%, SRK 6.2%) where the net implied duty is 35% low.
- [x] Rigorous-column fixture with side draws: recorded DWSIM 11
  `DistillationColumn` case (`column_dwsim11.json`) on a database-compound
  surrogate with two side draws, product ordering, and duties. Assay
  pseudo-component columns still fail to converge in the open DWSIM build
  and are documented as the remaining gap.
- [x] Inside-Out solver, step 1: column contracts (`ColumnSpec`,
  `ColumnResult`, `ColumnSolver`, `SideDrawSpec`) and the Thomas tridiagonal
  kernel with singular-pivot detection.
- [x] Inside-Out solver, step 2: MESH residual and stage model
  (`StageState`, `StageLoad`, `MeshResiduals`) with provider-generic phase
  enthalpies, verified to vanish on converged flash and hand-balanced
  three-stage states and to detect inter-stage perturbations.
- [x] Inside-Out solver, step 3: Boston-Sullivan inner loop (`K = b Kb`,
  per-component tridiagonal M solve, bubble-point scale update, rigorous K
  refresh). The paper's theta-linearized simultaneous update is the
  documented next refinement.
- [x] Inside-Out solver, step 4: outer loop with damped, bounded per-stage
  T/V Newton updates (quasi-Newton Jacobian from K(T) and phase enthalpies),
  converging on max|dT| and max|dV|/V.
- [ ] DWSIM water/ethanol reproduction (step 4 validation): blocked on three
  missing pieces, not attempted with a fudged tolerance:
  1. real-component support in the providers (water/ethanol are not on the
     hydrocarbon slate);
  2. spec-driven boundaries (reflux ratio, bottoms molar flow) in the
     outer-loop configuration;
  3. an activity-model provider (NRTL or CPA) to match DWSIM's NRTL
     thermodynamics.
  The recorded hydrocarbon column fixture is the validation target until
  then.
- [x] Solver upgrade: opt-in instant propagation (zero stream lag) and
  Wegstein recycle convergence with snapshot/restore around iterations;
  default lagged path unchanged and byte-identical.

Gates: ideal and NeqSim flash agree on golden cases within stated bands; mass
and energy closure below 0.1%; deterministic replay preserved; the default
lumped path stays pure Python and byte-identical.

## Phase 3 — observer network

- Add synthetic camera, thermal, and LiDAR artifacts with calibration metadata.
- Add Quest spatial annotations and inspection-request inputs.
- Add synthetic UAV sortie packages while active missions remain immutable.
- Add FieldMind-style bounded JetStream publishing and replay.

## Phase 4 — external governed execution sandbox

- Freeze a canonical TypedWorld physical-resource extension.
- Replace the local authority fixture with canonical policy and approval
  integration while preserving expiry, idempotency, and independent readback.
- Add a MIG-backed simulator-only execution adapter.
- Keep all real industrial and aircraft control out of scope until separate
  hardware, regulatory, and safety gates are satisfied.
