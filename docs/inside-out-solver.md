# Plan: Inside-Out column solver and the limitations it closes

Status: proposed. Owner: fidelity track (Phase 2C). No code yet.

## Why

The rigorous-column work hit a hard wall: columns fed with assay
pseudo-components do not converge in DWSIM 11.0.1's open build (Wang-Henke
and Naphtali-Sandholm both fail; the Inside-Out solver is in DWSIM Plus).
That blocks the last three fidelity items:

1. an assay-grade rigorous column fixture,
2. validation of the opt-in VDU equilibrium routing,
3. a CDU/VDU column unit in Desalter itself.

Inside-Out is the standard industrial answer for wide-boiling columns, and
implementing it in Desalter removes the upstream dependency entirely.

## Algorithm (Boston & Sullivan, 1974; Boston & Britt, 1974)

MESH equations per stage `j` and component `i`, with feeds `F`, side draws
`D`, heat `Q`:

```text
M:  L_{j-1} x_{j-1,i} + V_{j+1} y_{j+1,i} + F_j z_{j,i}
    - (L_j + D_j) x_{j,i} - (V_j + (side vapor)) y_{j,i} = 0
E:  sum_i x_{j,i} = 1,  sum_i y_{j,i} = 1
H:  L_{j-1} h_{j-1} + V_{j+1} H_{j+1} + F_j h_F,j
    - (L_j + D_j) h_j - V_j H_j + Q_j = 0
K:  y_{j,i} = K_{j,i} x_{j,i}
```

Inside-Out works in two nested loops.

**Inner loop (per stage, fixed T and V):** approximate K-values with

```text
K_{j,i} ~ k_{b,j} * a_i * Kb_{j,i}
k_{b,j} = b_j / (T_j + c_j)
Kb_{j,i} = exp(A_i - B_i / (T_j + C_i))        (two-parameter model)
a_i   = ideal-solution volatility scale
```

Linearize the approximate M and E equations into a tridiagonal system in
`x_{j,i}`, solve by Thomas elimination for each component, normalize, and
get `y`. This is cheap: O(nc * nt) per sweep.

**Outer loop (per stage, update T and V):** with compositions from the inner
loop, solve the equilibrium conditions by a 2x2 Newton step on each stage:

```text
f1(T_j, V_j) = sum_i K_{j,i}(T_j) x_{j,i} - 1      (equilibrium)
f2(T_j, V_j) = sum_i (K-1) x_{j,i} ...             (energy/phase condition)
```

with the full K-values from the chosen thermodynamic provider evaluated per
stage. Updates are damped; stages go from top to bottom with `L_j = V_j -
V_{j+1} + ...` from the summations.

**Structure:** inner tridiagonal sweeps are cheap and stable; the expensive
EOS evaluations stay in the outer loop, one evaluation per stage per outer
iteration. That is why it handles wide boiling ranges where bubble-point
methods stall.

## Implementation steps

Each step is a PR with tests; the previous step keeps working.

1. **Solver interfaces (no numerics yet).**
   `desalter/column/solver.py`: `ColumnSpec`, `ColumnResult`,
   `ColumnSolver` protocol. `desalter/column/tridiagonal.py`: Thomas
   elimination with unit tests on known systems and singular cases.
2. **MESH residual and stage model.**
   `desalter/column/mesh.py`: given stage feeds, draws, T, V, L and a
   `ThermoProvider`, evaluate M, E, H residuals. Tests: a converged column
   must have residuals ~0; residual signs documented.
3. **Inner loop (Boston-Sullivan).**
   Tridiagonal per component, normalization, K-linearization parameters.
   Tests against an analytic binary case and the recorded water/ethanol
   column.
4. **Outer loop (T and V update).**
   Per-stage Newton with numerical or analytic Jacobian, damping, bounds
   (`0 <= V_j <= total`), convergence by max |dT| and |dV|/V. Tests:
   water/ethanol matches the DWSIM recorded result within tolerance.
5. **Column unit `RigorousCDU`.**
   Feed characterization, side draws with draw specs, condenser/reboiler
   specs (reflux ratio, bottoms flow), pumparounds as external exchangers,
   product streams with T/P/composition, and an equilibrium flash at the
   furnace outlet. Fault hooks (fouling reduces pumparound duty, etc.) and
   standard sensors.
6. **Oracle comparison.**
   Run the recorded DWSIM fixtures (flash and column), then attempt the
   assay-PC column with our solver, where DWSIM's open build failed.
7. **Performance.**
   Cache K-values and properties; vectorize with numpy; target a
   100 kg/s, 30-PC, 40-stage CDU in seconds per simulated hour.

## Acceptance criteria

- Water/ethanol column reproduces the DWSIM recorded duties and flows
  within 2%.
- The recorded DWSIM column fixture is reproduced within 5% on product
  flows and duties.
- An assay-PC CDU column converges to residuals below 1e-6 where DWSIM's
  open build fails.
- Energy closure of the converged column below 0.1%.
- Deterministic: fixed iteration limits, no wall-clock termination, same
  input gives identical output.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Wide-boiling convergence is hard; the approximate K model can diverge | Start with the binary case; damp updates; fall back to a bubble-point retry; bound stage temperatures |
| Pseudo-component properties are inconsistent between providers | Use the registry's Tb/SG/MW and the NeqSim EOS; validate against the DWSIM flash fixture |
| Performance (EOS calls dominate) | Cache by (T, P, comp); evaluate the outer loop only per stage; vectorize |
| Scope creep into a full refinery solver | Keep the column unit separate from the lumped units; no engine changes until the unit passes the oracle |

## What this closes

```text
assay-column convergence  -> our solver, not DWSIM's open build
VDU equilibrium validation -> a converged column to compare against
CDU/VDU column unit       -> RigorousCDU consuming the solver
```

It does not close characterization alignment (the ideal-vs-PR flash
fraction gap); that stays a separate item.

## Decision record: the water/ethanol gap

Measured on 2026-12-19: NeqSim's NRTL and DWSIM's NRTL disagree at the same
compositions by +1.65 K (x_ethanol 0.8076) and +4.68 K (x_ethanol 0.3975)
bubble temperature. Near the azeotrope the relative volatility is close to
one, so that model difference, not the outer-loop iteration, dominates the
column solution: our solver converges to a different model's answer.

Consequence: theta-linearization and azeotrope-aware initialization were
deferred. They improve convergence of our own solver but cannot reproduce
DWSIM's duties while the activity models differ.

Next slice, in order:

1. Obtain DWSIM's NRTL binary parameters. They are compiled into DWSIM's
   database assemblies (the install's data/ directory only has UNIFAC and
   reaction data). Two viable routes:
   - read the parameter source from the DWSIM GitHub repository, or
   - sample DWSIM's activity coefficients through its NRTL flash at several
     compositions and regress A12, A21, alpha (inverse fit).
2. Add a pure-Python NRTL activity model with that parameter set to the ideal
   provider, and validate gamma against NeqSim/DWSIM at several compositions.
3. Re-run the 20-stage case; only then add theta-linearized outer updates and
   azeotrope-aware initialization.
