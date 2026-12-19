# Thermodynamic seam and crude assay

This slice adds an optional thermodynamic boundary and a crude assay model. It
does not change the default simulation path: the engine and every unit keep
their lumped behavior, and a run produces byte-identical artifacts with or
without this package.

## Boundary

```text
CrudeAssay (TBP, API, sulfur, H2S)
  -> characterize() -> AssaySplit (mass fractions on the crude slate)
  -> AssaySplit.stream() -> core Stream

Stream -> ThermoProvider.flash()        -> PhaseState (vapor, liquid, beta)
       -> ThermoProvider.properties()   -> ThermoProperties (MW, cp, density)

IdealThermo additionally exposes vapor_pressure() and k_values();
NeqSimThermo additionally exposes k_values().
```

A provider is a numerical backend only. It owns no simulator state, no control
authority, and no evidence contracts. Implementations are deterministic and
must not mutate the input stream.

## Crude assay

`desalter.thermo.assay.CrudeAssay` is a Pydantic model with:

- `api_gravity`, `sulfur_wt_pct`, `h2s_wt_pct`;
- a cumulative TBP curve (`temperature_k`, `cumulative_mass_pct`), validated
  strictly increasing in both coordinates.

`characterize()` maps the curve onto `CRUDE_SLATE` by mass between cut points.
Default cut points are the midpoints between adjacent pseudo-component normal
boiling points; explicit cut points can be supplied. H2S is carved out of the
slate as a light-end contaminant, because it is not a TBP cut.

Bulk properties use the API-recommended Riazi-Daubert extended correlation:

```text
MW = 42.965 exp(2.097e-4 Tb - 7.78712 SG + 2.08476e-3 Tb SG)
     Tb^1.26007 SG^4.98308
```

Validated for MW 70-700, Tb 300-850 K, API 14-93; outside that range it is an
extrapolation. Sulfur is carried as split metadata only, because `Stream` has
no contaminant vector yet.

## Ideal provider

`IdealThermo` implements Raoult's law:

```text
K_i    = Psat_i(T) / P
Psat_i = 101.325 kPa exp(-dHvap/R (1/T - 1/Tb_i))
dHvap  = 88 J/(mol K) Tb_i            (Trouton's rule)
```

`Tb` comes from the existing pseudo-component slate, so no new constants are
introduced and the correlation is exact at each normal boiling point. The flash
solves Rachford-Rice by fixed-count bisection (deterministic), converts mole
fractions back to mass fractions, and splits the mass flow using the molar
vapor fraction and each phase's molecular weight.

## Pseudo-component generation

`generate_pseudo_components(assay, n_cuts)` cuts an assay into N equal-mass
pseudo-components for the rigorous path. Per-cut properties come from:

- boiling point at the cut's mass midpoint (TBP interpolation);
- gravity from a constant Watson characterization factor anchored at the
  assay's T50 and bulk gravity: `SG_i = (1.8 Tb_i)^(1/3) / K`, the standard
  screening assumption when no per-cut gravity curve is reported;
- molecular weight from Riazi-Daubert.

`Stream.comp` stays a plain `dict[str, float]`, so cut properties live in a
name-keyed registry (`desalter.thermo.registry`) that both providers consult
before falling back to the fixed slate. Conflicting re-registration of a name
is rejected. The default lumped engine never populates the registry, and
`NeqSimThermo.fluid_from_assay()` builds a characterized fluid directly.

## NeqSim provider (optional)

`NeqSimThermo` runs an SRK flash through [NeqSim](https://github.com/equinor/neqsim)
(Apache-2.0, Equinor) via JPype. It is an optional extra because it needs a JVM:

```bash
export JAVA_HOME=/path/to/jdk   # Java 17 or newer
uv sync --extra neqsim
```

The mapping is explicit:

- pseudo-components become TBP fractions using `Tb` and `MW` from the slate
  plus a documented representative specific gravity (`PSEUDO_COMPONENT_SG`);
- real slate species (H2, H2S, ethylene, propylene) are added by name from
  NeqSim's component database;
- NeqSim pressures are bara, so `Stream.P` (kPa) is divided by 100;
- phase compositions are read back by component index, not by NeqSim's
  generated names, and converted to mass fractions.

The JVM is process-global; instances share it. Tests under
`tests/test_neqsim_provider.py` skip when the extra or JVM is absent, and CI
runs them in a Java 17 job.

## Energy accounting

`desalter.thermo.energy` accounts enthalpy flows over a live `Simulation`
state without feeding back into unit behavior. Per unit, the implied duty is
`sum(H outputs) - sum(H inputs)` in kW; for non-reactive units that is the
furnace or cooler duty, for reactors it lumps heat of reaction and holdup
accumulation (the lumped models do not separate those terms).

The flowsheet identity is exact by construction:

```text
sum(implied duties) = H_boundary_out - H_feeds + stream_lag + mixing_defect + residual
```

`stream_lag` is the engine's one-step input resolution and vanishes at steady
state; `mixing_defect` is the enthalpy absorbed by temperature-averaged mixing
(cp is nonlinear in T); `residual` is numerical identity error (~0). The 0.1 %
closure gate runs on the settled CDU -> FCC reference config; the full
scenario with continuous dynamics (coker cycle, catalyst decay) is bounded at
0.5 % physical non-closure with the terms reported explicitly.

Two duty bases exist. The net unit implied duty above nets over all products
and excludes a column's internal reflux. The heater basis
(`heater_duty_kw`) integrates the feed to furnace conditions using the
equilibrium enthalpy, including the heat of vaporization from the provider's
flash. Against the recorded DWSIM fixture, the heater basis agrees within
9.0 % (ideal) and 6.2 % (SRK), where the net implied duty is 35 % low.

Provider reference states differ (ideal: liquid at 298.15 K; NeqSim: internal
reference), so only same-provider enthalpy differences enter the accounting.

## Deliberately not implemented

- No liquid activity model, Poynting correction, or critical behavior in the
  ideal provider (NeqSim supplies EOS behavior when the extra is installed).
- No enthalpy or energy balance; the providers return density but not H.
- Contaminants are absolute stream flows (kg/s) derived from the assay at the
  feed boundary; units do not yet partition them per cut. Total sulfur
  overlaps with H2S sulfur in the composition by design (screening
  simplification).

The next step is provider enthalpy and an energy balance, so the rigorous
provider can drive a real CDU column. DWSIM remains the out-of-process
validation oracle.
