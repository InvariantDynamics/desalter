# SPEC.md — refinery_sim: Petrochemical Refinery Simulator for AI World Modeling

## 1. Purpose
A Python package simulating a full refinery + petrochemical complex with simplified
lumped dynamics. Produces AI-world-model training data: sensor time series, product
compositions/yields, control actions, labeled fault events.

Python 3.11+. Dependencies: numpy, pandas, pyarrow (Parquet), pydantic (config), PyYAML.
No heavy thermo libraries (no CoolProp/thermo) — everything self-contained.

## 2. Package layout
```
refinery_sim/
├── __init__.py            # exports: Simulation, run_scenario
├── __main__.py            # python -m refinery_sim run ...
├── core/
│   ├── components.py      # pseudo-component slate & property mixing
│   ├── stream.py          # Stream: flow (kg/s), T (K), P (kPa), composition (mass frac dict)
│   ├── unit.py            # UnitBase abstract class
│   └── engine.py          # Simulation engine: fixed-dt loop, unit ordering, recycle iteration
├── units/
│   ├── cdu.py             # CrudeUnit (CDU+VDU combined, cut-point yields)
│   ├── fcc.py             # FluidCatCracker (riser: conversion f(T, cat/oil, deactivation))
│   ├── hydrocracker.py    # Hydrocracker (conversion + H2 consumption)
│   ├── coker.py           # DelayedCoker (simplified drum cycle → gas/LCGO/coke)
│   ├── hydrotreater.py    # Hydrotreater (S/N removal %, H2 use)
│   ├── reformer.py        # NaphthaReformer (RON → aromatics yield, H2 byproduct)
│   ├── sulfur.py          # AmineUnit + ClausUnit + TGTU (combined block)
│   ├── steam_cracker.py   # SteamCracker (naphtha → ethylene/propylene etc., severity f(T))
│   ├── aromatics.py       # AromaticsComplex (reformate → BTX split)
│   └── polymer.py         # Polymerizer (PE from ethylene, PP from propylene, CSTR)
├── control/
│   ├── pid.py             # PID controller (anti-windup)
│   └── valve.py           # first-order valve actuator with stiction option
├── faults/
│   ├── library.py         # Fault classes: Fouling, PumpTrip, ValveStiction,
│                          # SensorDrift, SensorBias, FeedChange, CatalystDecay, UtilityLoss
│   └── scheduler.py       # Scenario scheduler: inject faults at times, from YAML config
├── datalogger/
│   ├── tags.py            # Tag naming: {UNIT}.{MEAS}.{IDX} e.g. FCC.REACTOR.T.01
│   ├── schema.py          # dataset schema + tag dictionary (JSON metadata)
│   └── logger.py          # BufferedLogger → Parquet (long format) + faults.csv + meta.json
├── scenarios/
│   ├── normal_72h.yaml
│   ├── fault_campaign.yaml
│   └── loader.py          # pydantic config models
└── cli.py                 # run / list-units / validate-config
tests/
├── test_mass_balance.py
├── test_units.py
├── test_faults.py
└── test_dataset.py
README.md
pyproject.toml
```

## 3. Core contracts (SACRED — implement exactly)

### 3.1 Stream (core/stream.py)
```python
@dataclass
class Stream:
    flow: float            # kg/s, >= 0
    T: float               # K
    P: float               # kPa
    comp: dict[str, float] # mass fractions of pseudo-components, sum ≈ 1
    def mix(self, other: "Stream") -> "Stream": ...   # mass-weighted T/comp
```

### 3.2 Pseudo-components (core/components.py)
Fixed slate: `["LPG","NAPHTHA","KEROSENE","DIESEL","VGO","RESID","FUEL_GAS",
"H2","H2S","ETHYLENE","PROPYLENE","BTX","COKE"]`
Each has MW, cp(T) linear fit, Tb. Provide `mix_props(comp)` → dict(mw, cp).

### 3.3 UnitBase (core/unit.py)
```python
class UnitBase(ABC):
    name: str
    def __init__(self, name: str, params: dict[str, Any]): ...
    def register_io(self, inputs: dict[str, Stream], outputs: dict[str, Stream]) -> None
    @abstractmethod
    def step(self, dt: float, t: float) -> None: ...   # advance dynamics, update outputs
    def sensors(self) -> dict[str, float]: ...          # tag-suffix → value, incl. noise+fault effects
    def actuators(self) -> dict[str, float]: ...        # tag-suffix → value (valve %, setpoints)
    def apply_fault(self, fault: "Fault") -> None: ...
    def clear_fault(self, fault_id: str) -> None: ...
```
Dynamics pattern: each unit has internal states (holdup level, T, catalyst activity);
first-order ODEs integrated with explicit Euler at engine dt; steady-state performance
maps (yield tables / conversion correlations) applied to current state. Sensor values =
true state + Gaussian noise (sigma per tag type) + active sensor faults.

### 3.4 Engine (core/engine.py)
```python
class Simulation:
    def __init__(self, config: ScenarioConfig): ...
    def run(self) -> RunResult   # writes dataset, returns paths
```
- Fixed dt (default 1.0 s), duration from config.
- Execution order: topological by stream graph; one Picard iteration per step for recycles (FCC slurry recycle, H2 loop) — previous-step value reused (no inner loop, keeps it simple).
- Controllers update each step (flow/level/pressure/temperature PIDs per unit, from config `control_loops`).
- Fault scheduler injects/clears faults by time; every injection/clearing logged to faults.csv.
- Logger samples every `sample_every` steps (default 60 → 1/min).

### 3.5 Fault base (faults/library.py)
```python
class Fault(ABC):
    id: str; fault_type: str; unit: str; start: float; end: float | None
    severity: float  # 0..1
    labels: dict     # extra columns for dataset
```

## 4. Unit models (simplified dynamics — mandatory behaviors)
- **CDU**: crude feed comp → cut yields via TBP-ish cut points (adjustable); furnace T state;
  outputs: LPG, naphtha, kerosene, diesel, VGO→VDU section → LVGO/HVGO + resid.
- **FCC**: VGO feed → riser; conversion = base(T) * cat_activity * (cat/oil); yields shift
  gasoline/LPG/coke/gas; regenerator coke burn state; catalyst activity decays slowly,
  regenerates; Fault: CatalystDecay accelerates decay.
- **Hydrocracker**: VGO feed, conversion f(T, H2 partial pressure), yields diesel/kerosene/
  naphtha; H2 consumed per conversion.
- **DelayedCoker**: resid → gas/LPG/naphtha/LCGO/coke; drum cycle simplified as slow
  switching yield modifier (period configurable, default 16 h).
- **Hydrotreater** (×2 instances: naphtha, diesel): S/N removal %, small H2 consumption,
  H2S in offgas.
- **NaphthaReformer**: hydrotreated naphtha → reformate (BTX-rich) + H2 (feeds H2 network);
  severity f(T).
- **Sulfur block**: all H2S streams → amine absorber → Claus (2 H2S + SO2 → 3/n Sn),
  recovery ~95% × TGTU 99% → sulfur product; emissions tag.
- **SteamCracker**: naphtha + steam → ethylene/propylene/C4s/pyrolysis gasoline/fuel gas;
  severity f(coils outlet T); coil T state with fouling fault reducing heat transfer.
- **AromaticsComplex**: reformate → benzene/toluene/xylenes split (fixed split factors ± noise).
- **Polymerizer**: ethylene→PE, propylene→PP; CSTR with first-order conversion f(T, catalyst feed).

## 5. Topology (default flowsheet)
Crude → CDU → {LPG→product, Naphtha→NaphthaHT→[Reformer→Aromatics | SteamCracker],
Kerosene→product, Diesel→DieselHT→product, VGO→[FCC | Hydrocracker], Resid→Coker}
FCC: gasoline→product, LPG→product. Hydrocracker: diesel/jet/naphtha→product.
Coker: LCGO→DieselHT. H2 network: Reformer→{Hydrocracker, Hydrotreaters, SteamCracker}.
SteamCracker: ethylene→PE, propylene→PP, pygas→Aromatics. All H2S→Sulfur block.
Material not otherwise routed → FUEL_GAS (fuel header) or product sinks. Mass in ≈ mass out
each step within 1% (tested).

## 6. Dataset schema (datalogger/schema.py)
`sensors.parquet` long format: `time_s (float64), tag (str), value (float64), unit_id (str),
kind (str in {sensor, actuator, setpoint})`
`compositions.parquet`: `time_s, stream_id, component, mass_frac`
`faults.csv`: `fault_id, fault_type, unit, start_s, end_s, severity, description`
`fault_labels.parquet`: `time_s, fault_id, unit, fault_type, severity, active (bool)` — one row
per (sample time, active fault).
`meta.json`: run config, tag dictionary (tag → description, engineering units, expected range),
pseudo-component list, dt, sampling rate, package version.

## 7. CLI
```
python -m refinery_sim run --scenario scenarios/normal_72h.yaml --out runs/normal/
python -m refinery_sim run --scenario scenarios/fault_campaign.yaml --duration 259200 --dt 1.0 --out runs/faults/
python -m refinery_sim list-units
```

## 8. Acceptance criteria (verifier checklist)
1. `pip install -e .` succeeds; all tests pass.
2. Normal 72 h run at dt=1 s completes; hourly mass closure |in-out|/in < 1%.
3. All sensor values within physical ranges declared in meta.json (±3σ noise ok).
4. fault_campaign injects ≥6 fault types; fault_labels.parquet matches faults.csv windows.
5. Product yields plausible: FCC gasoline 40–55 wt%, reformer H2 2–4 wt% of feed,
   steam cracker ethylene 25–35 wt% at design severity.
6. Dataset files per §6 exist with exact schemas.
