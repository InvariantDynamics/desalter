# Solver modes

The engine ships two propagation modes, selected by the scenario's `solver`
block. The default is the historic behavior and is byte-identical to all
previous runs.

## Lagged (default)

```yaml
solver: { propagation: lagged }   # implicit when the block is absent
```

All unit inputs resolve from previous-step outputs, then controllers, faults,
and units step. Recycles carry a one-step Picard lag. Deterministic and fast;
the stream lag is reported by the energy accounting layer (`stream_lag`).

## Instant

```yaml
solver:
  propagation: instant
  recycle: { method: wegstein, tol: 1.0e-8, max_iter: 50 }
```

Each forward unit consumes the current-step outputs of units that already
stepped this pass (sequential-modular semantics), so acyclic stream lag is
exactly zero even during transients. Cycle edges (tear streams) are detected
by reachability at build time; units on cycles are iterated to convergence:

- `lag`: one Gauss-Seidel sweep (tear edges keep one step of lag).
- `fixed`: direct substitution until `tol` or `max_iter`.
- `wegstein`: bounded Wegstein extrapolation on the tear vector
  `[flow, T, P, comp...]`, elementwise with the slope clipped to [-5, 0].

Recycle iteration snapshots and restores cycle-unit state, so convergence
passes never double-integrate unit dynamics; after convergence a final pass
leaves unit state consistent with the converged streams. Iteration count and
residual are exposed as `sim.last_recycle_iterations` /
`sim.last_recycle_residual`. Everything is deterministic: fixed iteration
bounds, no wall-clock termination.

## Gates

- Lagged mode: all data artifacts byte-identical; `meta.json` gains the
  documented `solver` key in `run_config`.
- Instant mode: stream lag is zero during a feed transient; steady state
  matches lagged mode; FCC slurry-recycle loop converges within tolerance;
  Wegstein converges in no more iterations than direct substitution.
