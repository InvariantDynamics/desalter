"""Outer loop of the Inside-Out solver: per-stage temperature and vapor updates.

Given the inner-loop compositions, each stage updates variables from its
remaining MESH equations:

- equilibrium (bubble point): ``E_j = sum_i K_{j,i} x_{j,i} - 1 = 0`` -> ``T_j``
- enthalpy: ``H_j = 0`` -> ``V_j`` for j >= 2 (stage 1 updates the condenser
  duty, since the top vapor flow is fixed by the configuration)

The 2x2 Newton uses a quasi-Newton Jacobian: compositions are frozen from the
inner loop, ``dE/dT`` comes from a finite difference of the rigorous K-values,
and ``dH/dT`` from finite differences of the phase enthalpies. Neighbor-stage
coupling is dropped (standard decoupling); the inner loop re-solves it.

Damping and bounds: temperature steps are clipped, vapor steps are limited to
a fraction of the current flow, and both stay inside physical bounds.
Convergence is ``max|dT|`` and ``max|dV|/V``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.stream import Stream
from .inner import InnerResult, inner_loop
from .mesh import (StageLoad, StageState, mesh_residuals,
                   phase_molar_enthalpy)

_T_MIN = 150.0
_T_MAX = 1500.0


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


def outer_loop(temperatures_K: Sequence[float], vapor_flows: Sequence[float],
               loads: Sequence[StageLoad], pressure_kPa: Sequence[float],
               provider, reboiler_duty_kW: float = 0.0, *,
               tol_T: float = 1e-4, tol_V: float = 1e-4,
               max_iterations: int = 50, damping: float = 0.6,
               max_delta_T: float = 40.0, max_delta_V_frac: float = 0.5) -> OuterResult:
    """Converge T and V at fixed feeds, draws, pressures, and boundary flows."""
    n = len(temperatures_K)
    if n == 0 or len(vapor_flows) != n or len(loads) != n or len(pressure_kPa) != n:
        raise ValueError("temperatures, vapor flows, loads, and pressures must be "
                         "non-empty and equal length")

    T = [float(t) for t in temperatures_K]
    V = [float(v) for v in vapor_flows]
    v1 = V[0]  # fixed by the configuration
    inner = inner_loop(T, V, loads, pressure_kPa, provider)
    max_dT = max_dV = float("inf")
    q_cond = 0.0
    converged = False
    iteration = 1

    for iteration in range(1, max_iterations + 1):
        stages = [StageState(T=T[j], V=V[j], L=inner.liquid_flows_mol_s[j],
                             x=inner.x[j], y=inner.y[j]) for j in range(n)]
        loaded = [StageLoad(feed=loads[j].feed,
                            liquid_draw_mol_s=loads[j].liquid_draw_mol_s,
                            vapor_draw_mol_s=loads[j].vapor_draw_mol_s,
                            duty_kW=(reboiler_duty_kW if j == n - 1 else 0.0))
                  for j in range(n)]
        res = mesh_residuals(stages, loaded, pressure_kPa, provider)
        q_cond = -res.enthalpy_kW[0]  # stage 1 has no duty term; Q1 = -H1

        max_dT = max_dV = 0.0
        for j in range(n):
            xj, yj = inner.x[j], inner.y[j]
            k = provider.k_values(Stream(flow=1.0, T=T[j], P=pressure_kPa[j], comp=dict(xj)))
            e = sum(k.get(c, 0.0) * x for c, x in xj.items()) - 1.0

            delta = max(0.5, 1e-3 * T[j])
            k_hi = provider.k_values(Stream(flow=1.0, T=T[j] + delta,
                                            P=pressure_kPa[j], comp=dict(xj)))
            de_dT = (sum(k_hi.get(c, 0.0) * x for c, x in xj.items())
                     - sum(k.get(c, 0.0) * x for c, x in xj.items())) / delta
            dT = -e / de_dT if abs(de_dT) > 1e-12 else -e

            h_l = phase_molar_enthalpy(provider, T[j], pressure_kPa[j], xj, "liquid")
            h_v = phase_molar_enthalpy(provider, T[j], pressure_kPa[j], yj, "vapor")
            h_l_hi = phase_molar_enthalpy(provider, T[j] + delta, pressure_kPa[j], xj, "liquid")
            h_v_hi = phase_molar_enthalpy(provider, T[j] + delta, pressure_kPa[j], yj, "vapor")
            # H_j = ... - (L_j+D) h_j - (V_j+W) H_j + ...
            dh_dT = -((h_l_hi - h_l) * (inner.liquid_flows_mol_s[j] + loaded[j].liquid_draw_mol_s)
                      + (h_v_hi - h_v) * (V[j] + loaded[j].vapor_draw_mol_s)) / delta
            h_res = res.enthalpy_kW[j]

            dT = max(-max_delta_T, min(max_delta_T, dT)) * damping
            T[j] = max(_T_MIN, min(_T_MAX, T[j] + dT))
            max_dT = max(max_dT, abs(dT))

            if j == 0:
                continue  # Q1 is reported from H1; it does not feed back

            # L_{j-1} depends on V_j, so dH/dV = h_{j-1} - H_j.
            h_prev = (phase_molar_enthalpy(provider, T[j - 1], pressure_kPa[j - 1],
                                           inner.x[j - 1], "liquid") if j > 0 else 0.0)
            dh_dV = h_prev - h_v
            dV = (-(h_res + dh_dT * dT) / dh_dV) if abs(dh_dV) > 1e-12 else 0.0
            dV = max(-max_delta_V_frac * V[j], min(max_delta_V_frac * V[j], dV)) * damping
            V[j] = max(0.0, V[j] + dV)
            max_dV = max(max_dV, abs(dV) / max(V[j], 1e-9))

        V[0] = v1
        if max_dT < tol_T and max_dV < tol_V:
            converged = True
            break
        inner = inner_loop(T, V, loads, pressure_kPa, provider)

    return OuterResult(converged=converged, iterations=iteration, max_delta_T=max_dT,
                       max_delta_V_rel=max_dV, temperatures_K=tuple(T),
                       vapor_flows_mol_s=tuple(V), inner=inner,
                       condenser_duty_kW=q_cond)
