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

## Deliberately not implemented

- No liquid activity model, Poynting correction, or critical behavior in the
  ideal provider (NeqSim supplies EOS behavior when the extra is installed).
- No enthalpy or energy balance; the providers return density but not H.
- No pseudo-component property generation beyond the fixed slate.
- No contaminant partitioning beyond total H2S and sulfur metadata.

The next step is assay-driven pseudo-component generation and an energy
balance, so the rigorous provider can drive a real CDU column. DWSIM remains
the out-of-process validation oracle.
