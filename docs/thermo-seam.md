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
       -> ThermoProvider.k_values()     -> {component: K}
```

A provider is a numerical backend only. It owns no simulator state, no control
authority, and no evidence contracts. Implementations are deterministic and
must not mutate the input stream.

## Crude assay

`refinery_sim.thermo.assay.CrudeAssay` is a Pydantic model with:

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

## Deliberately not implemented

- No equation of state, liquid activity model, Poynting correction, or
  critical behavior.
- No enthalpy or energy balance; the provider returns density but not H.
- No pseudo-component property generation beyond the fixed slate.
- No contaminant partitioning beyond total H2S and sulfur metadata.

The next step replaces `IdealThermo` with a NeqSim-backed provider (Apache-2.0)
behind the same protocol, and uses DWSIM out of process as a validation oracle.
The assay interface stays the same; only the characterization backend changes.
