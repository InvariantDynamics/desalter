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

The `oracle-regen` GitHub workflow (manual dispatch, experimental) installs
DWSIM 9.0.5 and Mono on a Linux runner and executes `oracle/dwsim/`. The v1
script proves headless DWSIM operation with a heater + flash drum on database
compounds; assay-grade pseudo-compound feeds are the next iteration. Output
lands in a workflow artifact and is promoted into `fixtures/` by a reviewed
PR — never pushed directly.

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
product flow and TBP50 exactly. Its equilibrium flashes report the furnace
vapor fraction and VDU recovery as state; routing those into product flows
is v2, gated on a recorded DWSIM rigorous-column run.
