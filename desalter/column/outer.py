"""Outer loop of the Inside-Out solver: per-stage temperature and vapor updates.

Given the inner-loop compositions, each stage updates variables from its
remaining MESH equations:

- equilibrium (bubble point): ``E_j = sum_i K_{j,i} x_{j,i} - 1 = 0`` -> ``T_j``
- enthalpy: ``H_j = 0`` -> vapor flows

The 2x2 Newton uses a quasi-Newton Jacobian: compositions are frozen from the
inner loop, ``dE/dT`` comes from a finite difference of the rigorous K-values,
and ``dH/dT`` from finite differences of the phase enthalpies. Neighbor-stage
coupling is dropped for the temperature update; the inner loop re-solves it.

Two vapor pairings exist:

- default: the top vapor flow is fixed and stage j updates ``V_j`` locally;
- ``spec_pairing``: ``V_1`` and ``V_2`` are fixed by the caller (see
  :func:`boundary_from_specs`), and the enthalpy equations are solved for
  ``V_3..V_N`` *together* as one bidiagonal system, because each ``H_j``
  depends on ``V_j`` and ``V_{j+1}``. This coupled solve is what keeps
  close-boiling columns stable.

Damping and bounds: temperature steps are clipped, vapor steps are limited to
a fraction of the current flow, and every update keeps liquid flows
nonnegative. Convergence is ``max|dT|`` and ``max|dV|/V``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from ..core.stream import Stream
from .inner import InnerResult, inner_loop
from .mesh import (StageLoad, StageState, component_mol_s, mesh_residuals,
                   phase_molar_enthalpy)

_T_MIN = 150.0
_T_MAX = 1500.0


@dataclass(frozen=True)
class BoundaryFlows:
    """Boundary molar flows for a total condenser."""

    distillate_mol_s: float
    reflux_mol_s: float
    top_vapor_mol_s: float


def boundary_from_specs(condenser_spec: tuple[str, float, str],
                        reboiler_spec: tuple[str, float, str],
                        total_feed_mol_s: float) -> BoundaryFlows:
    """Boundary flows from a reflux-ratio and bottoms-flow specification.

    ``D = F - B``, ``L1 = R D``, and ``V2 = (R+1) D`` for a total condenser.
    """
    if condenser_spec[0].strip().lower() != "reflux ratio":
        raise ValueError("condenser spec must be 'Reflux Ratio'")
    if reboiler_spec[0].strip().lower() != "product molar flow rate":
        raise ValueError("reboiler spec must be 'Product Molar Flow Rate'")
    if "mass" in reboiler_spec[2].lower():
        raise ValueError("reboiler spec must be a molar flow")
    r, b = condenser_spec[1], reboiler_spec[1]
    d = total_feed_mol_s - b
    if r < 0.0 or d <= 0.0:
        raise ValueError(f"invalid specs: R={r}, D={d}")
    return BoundaryFlows(distillate_mol_s=d, reflux_mol_s=r * d,
                         top_vapor_mol_s=(r + 1.0) * d)


@dataclass(frozen=True)
class OuterResult:
    converged: bool
    iterations: int
    max_delta_T: float
    max_delta_V_rel: float
    temperatures_K: tuple[float, ...]
    vapor_flows_mol_s: tuple[float, ...]
    inner: InnerResult
    condenser_duty_kW: float
    reboiler_duty_kW: float = 0.0


def outer_loop(temperatures_K: Sequence[float], vapor_flows: Sequence[float],
               loads: Sequence[StageLoad], pressure_kPa: Sequence[float],
               provider, reboiler_duty_kW: float = 0.0, *,
               tol_T: float = 1e-4, tol_V: float = 1e-4,
               max_iterations: int = 50, damping: float = 0.6,
               max_delta_T: float = 40.0, max_delta_V_frac: float = 0.5,
               spec_pairing: bool = False) -> OuterResult:
    """Converge T and V at fixed feeds, draws, and pressures.

    Default pairing: the top vapor flow is fixed and stage j updates ``V_j``
    from its enthalpy equation (stage 1 reports the condenser duty).

    ``spec_pairing``: ``V_1`` and ``V_2`` are fixed by the caller (from
    :func:`boundary_from_specs`); the coupled enthalpy system updates
    ``V_3..V_N``, stage 1 reports the condenser duty and stage N the reboiler
    duty.
    """
    n = len(temperatures_K)
    if n == 0 or len(vapor_flows) != n or len(loads) != n or len(pressure_kPa) != n:
        raise ValueError("temperatures, vapor flows, loads, and pressures must be "
                         "non-empty and equal length")

    T = [float(t) for t in temperatures_K]
    V = [float(v) for v in vapor_flows]
    v1 = V[0]  # fixed by the configuration
    # Running net feed sum: L_j is nonnegative only when V_{j+1} clears it.
    running: list[float] = []
    acc = 0.0
    for load in loads:
        feed_mol = sum(component_mol_s(load.feed).values()) if load.feed is not None else 0.0
        acc += feed_mol - load.liquid_draw_mol_s - load.vapor_draw_mol_s
        running.append(acc)

    def vapor_floor(stage: int) -> float:
        # L_stage = V_{stage+1} + running[stage] - V_1 >= 0
        return max(0.0, v1 - running[stage])

    inner = inner_loop(T, V, loads, pressure_kPa, provider)
    max_dT = max_dV = float("inf")
    q_cond = q_reb = 0.0
    converged = False
    iteration = 1

    for iteration in range(1, max_iterations + 1):
        stages = [StageState(T=T[j], V=V[j], L=inner.liquid_flows_mol_s[j],
                             x=inner.x[j], y=inner.y[j]) for j in range(n)]
        loaded = [StageLoad(feed=loads[j].feed,
                            liquid_draw_mol_s=loads[j].liquid_draw_mol_s,
                            vapor_draw_mol_s=loads[j].vapor_draw_mol_s,
                            duty_kW=(reboiler_duty_kW
                                     if (j == n - 1 and not spec_pairing) else 0.0))
                  for j in range(n)]
        res = mesh_residuals(stages, loaded, pressure_kPa, provider)
        q_cond = -res.enthalpy_kW[0]  # stage 1 carries no duty term
        q_reb = -res.enthalpy_kW[n - 1] if spec_pairing else reboiler_duty_kW

        h_l = [phase_molar_enthalpy(provider, T[j], pressure_kPa[j], inner.x[j], "liquid")
               for j in range(n)]
        h_v = [phase_molar_enthalpy(provider, T[j], pressure_kPa[j], inner.y[j], "vapor")
               for j in range(n)]

        max_dT = max_dV = 0.0

        # --- temperature: per-stage Newton on the bubble-point equation
        for j in range(n):
            xj = inner.x[j]
            k = provider.k_values(Stream(flow=1.0, T=T[j], P=pressure_kPa[j], comp=dict(xj)))
            e = sum(k.get(c, 0.0) * x for c, x in xj.items()) - 1.0
            delta = max(0.5, 1e-3 * T[j])
            k_hi = provider.k_values(Stream(flow=1.0, T=T[j] + delta,
                                            P=pressure_kPa[j], comp=dict(xj)))
            de_dT = (sum(k_hi.get(c, 0.0) * x for c, x in xj.items())
                     - sum(k.get(c, 0.0) * x for c, x in xj.items())) / delta
            dT = -e / de_dT if abs(de_dT) > 1e-12 else -e
            dT = max(-max_delta_T, min(max_delta_T, dT)) * damping
            T[j] = max(_T_MIN, min(_T_MAX, T[j] + dT))
            max_dT = max(max_dT, abs(dT))

        # --- vapor
        if spec_pairing:
            m = n - 2  # unknowns V_3..V_N, equations H_2..H_{N-1}
            if m > 0:
                A = np.zeros((m, m))
                rhs = np.zeros(m)
                for row, j in enumerate(range(1, n - 1)):
                    # Unknowns are V_3..V_N, so V_k sits in column k-3.
                    if j >= 3:  # H_j depends on V_j (via the incoming liquid)
                        A[row, j - 3] += h_l[j - 1] - h_v[j]
                    A[row, j - 2] += h_v[j + 1] - h_l[j]  # H_j depends on V_{j+1}
                    rhs[row] = -res.enthalpy_kW[j]
                try:
                    du = np.linalg.solve(A, rhs)
                except np.linalg.LinAlgError:
                    du = np.zeros(m)
                for idx, j in enumerate(range(1, n - 1)):
                    step = damping * du[idx]
                    step = max(-max_delta_V_frac * V[j + 1],
                               min(max_delta_V_frac * V[j + 1], step))
                    V[j + 1] = max(vapor_floor(j), V[j + 1] + step)
                    max_dV = max(max_dV, abs(step) / max(V[j + 1], 1e-9))
        else:
            for j in range(1, n):
                delta = max(0.5, 1e-3 * T[j])
                h_l_hi = phase_molar_enthalpy(provider, T[j] + delta, pressure_kPa[j],
                                              inner.x[j], "liquid")
                h_v_hi = phase_molar_enthalpy(provider, T[j] + delta, pressure_kPa[j],
                                              inner.y[j], "vapor")
                dh_dT = -((h_l_hi - h_l[j]) * (inner.liquid_flows_mol_s[j] + loaded[j].liquid_draw_mol_s)
                          + (h_v_hi - h_v[j]) * (V[j] + loaded[j].vapor_draw_mol_s)) / delta
                dh_dV = h_l[j - 1] - h_v[j]  # L_{j-1} depends on V_j
                dV = (-(res.enthalpy_kW[j] + dh_dT * max_dT) / dh_dV
                      if abs(dh_dV) > 1e-12 else 0.0)
                dV = max(-max_delta_V_frac * V[j], min(max_delta_V_frac * V[j], dV)) * damping
                V[j] = max(vapor_floor(j - 1), V[j] + dV)
                max_dV = max(max_dV, abs(dV) / max(V[j], 1e-9))

        V[0] = v1
        if max_dT < tol_T and max_dV < tol_V:
            converged = True
            break
        inner = inner_loop(T, V, loads, pressure_kPa, provider)

    return OuterResult(converged=converged, iterations=iteration, max_delta_T=max_dT,
                       max_delta_V_rel=max_dV, temperatures_K=tuple(T),
                       vapor_flows_mol_s=tuple(V), inner=inner,
                       condenser_duty_kW=q_cond, reboiler_duty_kW=q_reb)
