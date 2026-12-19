# CDU oracle harness

Fixtures in `fixtures/` are typed contracts (`desalter.oracle.models`,
schema exported by `make contracts`) between a reference simulator and
Desalter's CDU models. The harness (`desalter.oracle.compare`) compares any
runner's per-product flows, TBP50, and furnace duty against a fixture's
expected values with the fixture's own tolerances.

## Provenance rules

- `provenance.interim: true` means the expected values come from the
  documented DWSIM Shortcut CDU erf-window formula
  (`desalter/oracle/generate.py`), not a recorded simulator run. Harness
  mechanics can be developed against interim fixtures; validation claims
  cannot.
- A validation-grade fixture is a recorded DWSIM run with the DWSIM version,
  the case definition, and the extraction script in `provenance`.

## Regenerating with DWSIM

The `oracle-regen` GitHub workflow (manual dispatch) runs DWSIM 11.0.1 on a
Linux runner via pythonnet (`oracle/dwsim/regenerate.py`): our 30-cut
pseudo-component set is registered through `WithPseudoComponent` (DWSIM
computes criticals via Riazi-Daubert/Lee-Kesler), then a furnace heater +
flash vessel and a vacuum heater + vessel are solved. The recorded run
(`oracle/dwsim/out/dwsim11_cdu.json`) is post-processed into
`oracle/fixtures/cdu_basecase_dwsim11.json` (`interim: false`). Both promote
into the repo by reviewed PR.

Recorded values (reference mid crude, 100 kg/s): furnace duty 92.9 MW,
atmospheric flash 70.8% vapor at 643 K/180 kPa, VDU recovery 38.4% of
atmospheric resid at 670 K/12 kPa.

## The rigorous-column fixture

`column_dwsim11.json` records a DWSIM 11 rigorous `DistillationColumn` with
two side draws (`desalter.oracle.models.OracleColumnCase`, 34th generated
schema): 20 stages, naphtha-VGO surrogate of four database compounds, PR
package, Naphtali-Sandholm solver, condenser 2.0 MW and reboiler 3.9 MW.
Regenerate with `regenerate.py --case column`.

Known limitation: columns fed with assay pseudo-components do not converge in
DWSIM 11.0.1's open build (Wang-Henke and Naphtali-Sandholm both fail, with or
without side draws), so the recorded column case uses database compounds. The
side-draw extraction, product ordering, and duty recording are validated; the
assay-column convergence needs the DWSIM Plus Inside-Out solver or interactive
column tuning.

## Current baseline

`run_lumped_cdu` (the existing sharp-cut `CrudeUnit`) against
`cdu_basecase_v1`:

```text
PASS  naphtha, kerosene flows and TBP50
FAIL  lpg (sharp cut at the slate boundary), diesel, and the lvgo/hvgo split
      (fixed 55/40/5 vacuum smear)
```

`AssayCDU` (`desalter/units/assay_cdu.py`) closes the cut-drawing gap: it
consumes the fixture feed at pseudo-component resolution and passes every
product flow and TBP50 exactly on both fixtures.

Against the recorded DWSIM fixture, the honest gaps are the flash fractions:
the ideal provider over-flashes (0.90 vs 0.71 recorded) and over-recovers at
vacuum (0.79 vs 0.38); the SRK provider moves the flash fractions closer.
The duty gap is closed by the equilibrium heater basis (`heater_duty_kw`):
84.6 MW ideal and 98.7 MW SRK against 92.95 MW recorded (6-9 %), where the
net unit implied duty is 35 % low. Remaining work is the characterization
alignment and a recorded rigorous-column fixture with side draws.
