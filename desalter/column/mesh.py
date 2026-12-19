"""MESH residual evaluation for a distillation column stage model.

Equations per stage ``j`` (1 = condenser, N = reboiler) and component ``i``:

```text
M: L_{j-1} x_{j-1,i} + V_{j+1} y_{j+1,i} + F_j z_{j,i}
   - (L_j + D_j) x_{j,i} - (V_j + W_j) y_{j,i} = 0
E: y_{j,i} - K_{j,i} x_{j,i} = 0
S: sum_i x_{j,i} - 1 = 0        (and the same for y)
H: L_{j-1} h_{j-1} + V_{j+1} H_{j+1} + F_j h_F,j + Q_j
   - (L_j + D_j) h_j - (V_j + W_j) H_j = 0
```

All flows are molar (mol/s); enthalpies are molar (kJ/mol) so the enthalpy
residual is in kW. ``D`` is the liquid side draw, ``W`` the vapor side draw.

Phase enthalpies come from the provider: liquid from the liquid-phase stream,
vapor from the vapor-phase stream. The ideal provider reports a single-phase
(liquid) enthalpy, so its vapor enthalpy adds the Trouton latent heat; NeqSim
already includes the phase change.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from ..core.components import COMPONENTS
from ..core.stream import Stream
from ..thermo.energy import equilibrium_enthalpy_flow
from ..thermo.registry import lookup_pseudo_component

_DEFAULT_MW = 100.0  # kg/kmol, matches core.components


# ---------------------------------------------------------------- utilities
def component_mw(component: str) -> float:
    """Molecular weight (kg/kmol), registry first, then the fixed slate."""
    pc = lookup_pseudo_component(component)
    if pc is not None:
        return pc.mw
    return COMPONENTS.get(component, {}).get("mw", _DEFAULT_MW)


def mole_fractions(comp: dict[str, float]) -> dict[str, float]:
    """Mass fractions -> mole fractions."""
    moles = {c: w / component_mw(c) for c, w in comp.items() if w > 0.0}
    total = sum(moles.values())
    if total <= 0.0:
        return {}
    return {c: n / total for c, n in moles.items()}


def mixture_mw(mole_frac: dict[str, float]) -> float:
    """Mixture molecular weight (kg/kmol) from mole fractions."""
    return sum(x * component_mw(c) for c, x in mole_frac.items())


def component_mol_s(stream: Stream) -> dict[str, float]:
    """Component molar flows of a Stream in mol/s."""
    if stream.flow <= 0.0:
        return {}
    return {c: stream.flow * w / component_mw(c) * 1000.0
            for c, w in stream.comp.items() if w > 0.0}


# ---------------------------------------------------------------- contracts
@dataclass(frozen=True)
class StageState:
    """Solved variables of one stage."""

    T: float                       # K
    V: float                       # mol/s vapor leaving upward
    L: float                       # mol/s liquid leaving downward
    x: dict[str, float] = field(default_factory=dict)  # liquid mole fractions
    y: dict[str, float] = field(default_factory=dict)  # vapor mole fractions

    def __post_init__(self) -> None:
        if self.T <= 0.0:
            raise ValueError("stage temperature must be positive")
        if self.V < 0.0 or self.L < 0.0:
            raise ValueError("stage flows cannot be negative")


@dataclass(frozen=True)
class StageLoad:
    """External terms on one stage."""

    feed: Stream | None = None
    liquid_draw_mol_s: float = 0.0   # D
    vapor_draw_mol_s: float = 0.0    # W
    duty_kW: float = 0.0             # Q, positive into the stage

    def __post_init__(self) -> None:
        if self.liquid_draw_mol_s < 0.0 or self.vapor_draw_mol_s < 0.0:
            raise ValueError("draws cannot be negative")


@dataclass(frozen=True)
class MeshResiduals:
    """Per-stage MESH residuals (zero on a converged column)."""

    material_mol_s: tuple[dict[str, float], ...]
    equilibrium: tuple[dict[str, float], ...]
    summation_x: tuple[float, ...]
    summation_y: tuple[float, ...]
    enthalpy_kW: tuple[float, ...]

    def max_abs(self) -> dict[str, float]:
        return {
            "material": max((max((abs(v) for v in r.values()), default=0.0)
                             for r in self.material_mol_s), default=0.0),
            "equilibrium": max((max((abs(v) for v in r.values()), default=0.0)
                                for r in self.equilibrium), default=0.0),
            "summation": max((max(abs(v) for v in (sx, sy))
                              for sx, sy in zip(self.summation_x, self.summation_y)),
                             default=0.0),
            "enthalpy_kW": max((abs(v) for v in self.enthalpy_kW), default=0.0),
        }


# ---------------------------------------------------------------- internals
def _phase_molar_enthalpy(provider, T: float, P: float,
                          comp: dict[str, float], phase: str) -> float:
    """Molar enthalpy (kJ/mol) of one phase at T/P."""
    s = Stream(flow=1.0, T=T, P=P, comp=comp)
    if phase == "liquid":
        return provider.properties(s).h * mixture_mw(comp) / 1000.0
    h = provider.properties(s).h
    latent = getattr(provider, "heat_of_vaporization", None)
    if latent is not None:  # single-phase provider: add the heat of vaporization
        h += latent(s)
    return h * mixture_mw(comp) / 1000.0


def _k_values(provider, T: float, P: float, x: dict[str, float]) -> dict[str, float]:
    s = Stream(flow=1.0, T=T, P=P, comp=x)
    fn = getattr(provider, "k_values", None)
    if callable(fn):
        return fn(s)
    ph = provider.flash(s)
    return {c: (ph.vapor.comp.get(c, 0.0) / ph.liquid.comp.get(c, 1e-30))
            for c in set(x) | set(ph.vapor.comp) | set(ph.liquid.comp)}


# ---------------------------------------------------------------- residuals
def mesh_residuals(stages: Sequence[StageState], loads: Sequence[StageLoad],
                   pressure_kPa: Sequence[float], provider) -> MeshResiduals:
    """Evaluate every MESH residual. Any stage count is allowed; a converged
    column is one where every returned value is zero within tolerance."""
    n = len(stages)
    if n == 0 or len(loads) != n or len(pressure_kPa) != n:
        raise ValueError("stages, loads, and pressures must be non-empty and equal length")

    material: list[dict[str, float]] = []
    equilibrium: list[dict[str, float]] = []
    summation_x: list[float] = []
    summation_y: list[float] = []
    enthalpy: list[float] = []

    h_l: list[float] = []
    h_v: list[float] = []
    for j in range(n):
        h_l.append(_phase_molar_enthalpy(provider, stages[j].T, pressure_kPa[j], stages[j].x, "liquid"))
        h_v.append(_phase_molar_enthalpy(provider, stages[j].T, pressure_kPa[j], stages[j].y, "vapor"))

    for j in range(n):
        st, load = stages[j], loads[j]
        feed_mol = component_mol_s(load.feed) if load.feed is not None else {}
        keys = sorted(set(st.x) | set(st.y) | set(feed_mol))

        l_prev = stages[j - 1].L if j > 0 else 0.0
        x_prev = stages[j - 1].x if j > 0 else {}
        v_next = stages[j + 1].V if j + 1 < n else 0.0
        y_next = stages[j + 1].y if j + 1 < n else {}

        material.append({
            c: (l_prev * x_prev.get(c, 0.0) + v_next * y_next.get(c, 0.0)
                + feed_mol.get(c, 0.0)
                - (st.L + load.liquid_draw_mol_s) * st.x.get(c, 0.0)
                - (st.V + load.vapor_draw_mol_s) * st.y.get(c, 0.0))
            for c in keys
        })

        k = _k_values(provider, st.T, pressure_kPa[j], st.x)
        equilibrium.append({c: st.y.get(c, 0.0) - k.get(c, 0.0) * st.x.get(c, 0.0)
                            for c in keys})

        summation_x.append(sum(st.x.values()) - 1.0)
        summation_y.append(sum(st.y.values()) - 1.0)

        feed_h = equilibrium_enthalpy_flow(load.feed, provider) if load.feed is not None else 0.0
        h_prev = h_l[j - 1] if j > 0 else 0.0
        hv_next = h_v[j + 1] if j + 1 < n else 0.0
        enthalpy.append(l_prev * h_prev + v_next * hv_next + feed_h + load.duty_kW
                        - (st.L + load.liquid_draw_mol_s) * h_l[j]
                        - (st.V + load.vapor_draw_mol_s) * h_v[j])

    return MeshResiduals(material_mol_s=tuple(material), equilibrium=tuple(equilibrium),
                         summation_x=tuple(summation_x), summation_y=tuple(summation_y),
                         enthalpy_kW=tuple(enthalpy))


def mesh_residuals_for_spec(stages: Sequence[StageState], loads: Sequence[StageLoad],
                            spec, provider) -> MeshResiduals:
    """Convenience wrapper using the spec's linear stage pressure profile."""
    pressures = [spec.stage_pressure_kPa(j + 1) for j in range(len(stages))]
    return mesh_residuals(stages, loads, pressures, provider)
