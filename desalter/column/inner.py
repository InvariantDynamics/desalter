"""Inner loop of the Inside-Out solver.

Structure follows Boston & Sullivan (1974): the equilibrium ratios are held in
the factored form

```text
K_{j,i} = b_j * Kb_{j,i}
```

The material equations are then linear in the liquid mole fractions and are
solved per component with the tridiagonal kernel, with liquid flows fixed by
the overall material balance. After each sweep the stage scale ``b_j`` is set
from the bubble-point equation ``sum_i K_{j,i} x_{j,i} = 1``, so the vapor
products are normalized exactly.

What this implementation does *not* yet do is the original paper's
theta-linearized update of ``Kb`` (a coupled Newton over all stages that
solves the liquid summation equations simultaneously). Here ``Kb`` is
refreshed from the rigorous provider between sweeps, which is the standard
successive-substitution variant. The theta update is the next refinement.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.stream import Stream
from .mesh import StageLoad, component_mol_s, mole_fractions
from .tridiagonal import solve_tridiagonal


@dataclass(frozen=True)
class InnerResult:
    """Converged (or best-attempt) inner-loop state."""

    converged: bool
    iterations: int
    residual: float                       # max |sum_i K x - 1| before the b update
    x: tuple[dict[str, float], ...]        # normalized liquid mole fractions
    y: tuple[dict[str, float], ...]        # normalized vapor mole fractions
    liquid_flows_mol_s: tuple[float, ...]
    k_scale: tuple[float, ...]             # b_j

    def __post_init__(self) -> None:
        n = len(self.x)
        if not (len(self.y) == len(self.liquid_flows_mol_s) == len(self.k_scale) == n):
            raise ValueError("inner-loop result arrays must have equal length")


def total_liquid_flows(vapor_flows: Sequence[float],
                       loads: Sequence[StageLoad]) -> tuple[float, ...]:
    """Liquid flows from the overall material balance around stages 1..j.

    ``L_j = V_{j+1} + sum_{m<=j}(F_m - D_m - W_m) - V_1`` with ``V_{N+1} = 0``.
    Assumes the summation equations hold, which the inner loop then drives.
    """
    n = len(vapor_flows)
    if len(loads) != n or n == 0:
        raise ValueError("vapor flows and loads must be non-empty and equal length")
    feeds: list[float] = []
    for load in loads:
        feed_mol = sum(component_mol_s(load.feed).values()) if load.feed is not None else 0.0
        feeds.append(feed_mol - load.liquid_draw_mol_s - load.vapor_draw_mol_s)
    v1 = vapor_flows[0]
    running = 0.0
    flows: list[float] = []
    for j in range(n):
        running += feeds[j]
        v_next = vapor_flows[j + 1] if j + 1 < n else 0.0
        liquid = v_next + running - v1
        if liquid < -1e-9:
            raise ValueError(f"inconsistent flows: negative liquid flow at stage {j + 1} "
                             f"({liquid:.6g} mol/s)")
        flows.append(max(liquid, 0.0))
    return tuple(flows)


def _initial_composition(loads: Sequence[StageLoad]) -> dict[str, float]:
    agg: dict[str, float] = {}
    for load in loads:
        if load.feed is None:
            continue
        for c, m in component_mol_s(load.feed).items():
            agg[c] = agg.get(c, 0.0) + m
    total = sum(agg.values())
    return {c: m / total for c, m in agg.items()} if total > 0 else {}


def inner_loop(temperatures_K: Sequence[float], vapor_flows: Sequence[float],
               loads: Sequence[StageLoad], pressure_kPa: Sequence[float],
               provider, *, tol: float = 1e-6,
               max_iterations: int = 50) -> InnerResult:
    """Solve one inner-loop pass at fixed temperatures and vapor flows."""
    n = len(temperatures_K)
    if n == 0 or len(vapor_flows) != n or len(loads) != n or len(pressure_kPa) != n:
        raise ValueError("temperatures, vapor flows, loads, and pressures must be "
                         "non-empty and equal length")
    liquid = total_liquid_flows(vapor_flows, loads)
    feed_mol = [component_mol_s(load.feed) if load.feed is not None else {}
                for load in loads]

    x0 = _initial_composition(loads)
    components = sorted(set(x0) | {c for f in feed_mol for c in f})
    if not components:
        raise ValueError("no components: give at least one feed")
    if not x0:
        x0 = {c: 1.0 / len(components) for c in components}

    def k_values(x: Sequence[dict[str, float]]) -> list[dict[str, float]]:
        return [provider.k_values(Stream(flow=1.0, T=temperatures_K[j],
                                         P=pressure_kPa[j], comp=dict(x[j])))
                for j in range(n)]

    x: list[dict[str, float]] = [dict(x0) for _ in range(n)]
    kb = k_values(x)          # rigorous K from the provider
    b = [1.0] * n             # stage scale: effective K = b_j * kb_{j,i}
    residual = float("inf")
    converged = False
    iteration = 0
    new_x: list[dict[str, float]] = list(x)
    new_y: list[dict[str, float]] = list(x)

    for iteration in range(1, max_iterations + 1):
        # Per-component tridiagonal M solve with the effective K = b * kb.
        solved = {c: [0.0] * n for c in components}
        for c in components:
            lower, diag, upper, rhs = [], [], [], []
            for j in range(n):
                kj = b[j] * kb[j].get(c, 0.0)
                diag.append(-((liquid[j] + loads[j].liquid_draw_mol_s)
                              + (vapor_flows[j] + loads[j].vapor_draw_mol_s) * kj))
                if j:
                    lower.append(liquid[j - 1])
                if j < n - 1:
                    # Incoming vapor from stage j+1 carries its effective K.
                    upper.append(vapor_flows[j + 1] * b[j + 1] * kb[j + 1].get(c, 0.0))
                rhs.append(-feed_mol[j].get(c, 0.0))
            xc = solve_tridiagonal(lower, diag, upper, rhs)
            for j in range(n):
                solved[c][j] = max(float(xc[j]), 0.0)

        # Bubble-point scale: with K = b*Kb, b_j = 1 / sum_i Kb_{j,i} x_{j,i}
        # makes sum_i y_{j,i} = 1 exactly.
        new_x, new_y, new_b = [], [], []
        residual = 0.0
        for j in range(n):
            raw = {c: solved[c][j] for c in components if solved[c][j] > 0.0}
            total = sum(raw.values())
            xj = {c: v / total for c, v in raw.items()} if total > 0 else dict(x[j])
            s = sum(kb[j].get(c, 0.0) * v for c, v in xj.items())
            if s <= 0.0:
                raise ValueError(f"stage {j + 1}: no vapor generated (sum Kb x = {s:.3g})")
            residual = max(residual, abs(b[j] * s - 1.0))
            bj = 1.0 / s
            yj = {c: bj * kb[j].get(c, 0.0) * xj[c] for c in xj}
            new_x.append(xj)
            new_y.append(yj)
            new_b.append(bj)

        delta = max((abs(new_x[j].get(c, 0.0) - x[j].get(c, 0.0))
                     for j in range(n) for c in components), default=0.0)
        delta = max(delta, max(abs(nb - ob) / ob for nb, ob in zip(new_b, b)))
        x, b = new_x, new_b
        if residual <= tol and delta <= tol:
            converged = True
            break
        kb = k_values(x)  # refresh the rigorous K at the new compositions

    return InnerResult(converged=converged, iterations=iteration, residual=residual,
                       x=tuple(x), y=tuple(new_y), liquid_flows_mol_s=liquid,
                       k_scale=tuple(b))
