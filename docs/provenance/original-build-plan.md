# Plan — Petrochemical Refinery Simulation for AI World Modeling

## Goal
Executable simulation software (Python package): full refinery, simplified dynamics,
producing sensor time series, product compositions/yields, control actions, and labeled
fault events as training data for AI world models.

## Scope (from user)
- Deliverable: executable simulation software
- Fidelity: full refinery, simplified dynamics (lumped models, first-order + yield-shift kinetics)
- Units: minimal CDU/VDU (feed header), FCC, hydrocracker, delayed coker,
  hydrotreaters, naphtha reformer, sulfur recovery (amine + Claus + TGTU),
  steam cracker, aromatics complex, polymerization
- Outputs: sensor TS (T/P/flow/level), compositions & yields, control actions/setpoints,
  labeled abnormal/fault events

## Architecture
`refinery_sim/` package:
1. `core/` — thermo-lite (pseudo-component properties, ideal-ish flashes),
   unit base class (state, step(dt), sensors, actuators, faults), stream/connectors
2. `units/` — CDU, VDU, FCC, hydrocracker, coker, hydrotreater, reformer, amine/Claus,
   steam cracker, aromatics (reformate split), polymerization (PE/PP)
3. `control/` — PID loops (flow/level/pressure/temperature), valve dynamics
4. `topology/` — refinery flowsheet wiring feed → products
5. `faults/` — fault library (fouling, pump trip, valve stiction, sensor drift/bias,
   feed composition change, catalyst deactivation, utility loss) with scenario scheduler
6. `datalogger/` — time-stamped sensor/composition/control/fault-label recording
   → Parquet/CSV + JSON metadata schema (units, tag dictionary, sampling rate)
7. `scenarios/` — config-driven runs (normal ops, ramp, fault injection campaigns)
8. `cli.py` — `python -m refinery_sim run --scenario x --duration 72h --dt 1s --out data/`

## Stage-Gate Workflow
- Stage 1 (design): one `plan` subagent → data schema + model equations spec (validate before coding)
- Stage 2 (build): `coder` subagent implements core + units + control + faults + logger
- Stage 3 (verify): `verifier` subagent runs simulation, checks mass balance ~closure,
  sensor ranges physical, fault labels correct, dataset schema complete
- Stage 4 (integrate): fix any failures, package, README, deliver zip/tarball + sample dataset

## Skills
- Stage 2–3: vibecoding-general-swarm (coding orchestration)
- No web/artifact skills needed (deliverable = code + data files)

## Deliverables
- `/mnt/agents/output/refinery_sim/` (package) + sample run dataset + README
