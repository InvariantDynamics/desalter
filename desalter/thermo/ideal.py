"""Ideal Raoult's law provider.

K-values are ``K_i = Psat_i(T) / P`` with the pure-component saturation
pressure from Clausius-Clapeyron:

    Psat = P_atm * exp(-dHvap/R * (1/T - 1/Tb))
    dHvap = 88 J/(mol*K) * Tb              (Trouton's rule)

``Tb`` comes from the existing pseudo-component slate, so the correlation
needs no new constants and is exact at each component's normal boiling point.

This is a screening model, not an equation of state: it ignores liquid
non-ideality, the Poynting correction, and critical behavior. Its purpose is
to make the provider seam executable and testable until a rigorous backend
(NeqSim) is adopted.
"""
from __future__ import annotations

import math

from ..core.components import COMPONENTS
from ..core.stream import Stream
from .provider import PhaseState, ThermoProperties
from .registry import lookup_pseudo_component

_R = 8.314462618        # J/(mol*K) == kJ/(kmol*K)
_P_ATM = 101.325        # kPa
_TROUTON = 88.0         # J/(mol*K), entropy of vaporization
_MAX_PSAT = 1.0e7       # kPa, keeps permanent gases finite at high T
_DEFAULT_TB = 500.0     # K, matches core.components._DEFAULT
_DEFAULT_MW = 100.0     # kg/kmol, matches core.components._DEFAULT
_RR_ITERATIONS = 100   # fixed bisection count keeps results deterministic
_T_REF = 298.15        # K, enthalpy reference for the ideal provider


def _mw(component: str) -> float:
    pc = lookup_pseudo_component(component)
    if pc is not None:
        return pc.mw
    return COMPONENTS.get(component, {}).get("mw", _DEFAULT_MW)


def _tb(component: str) -> float:
    pc = lookup_pseudo_component(component)
    if pc is not None:
        return pc.tb_k
    return COMPONENTS.get(component, {}).get("tb", _DEFAULT_TB)


def _mole_fractions(comp: dict[str, float]) -> dict[str, float]:
    """Mass fractions -> mole fractions on a 1-mol basis."""
    moles = {c: w / _mw(c) for c, w in comp.items() if w > 0.0}
    total = sum(moles.values())
    if total <= 0.0:
        return {}
    return {c: n / total for c, n in moles.items()}


def _mass_fractions(frac: dict[str, float]) -> dict[str, float]:
    """Mole fractions -> mass fractions."""
    masses = {c: x * _mw(c) for c, x in frac.items() if x > 0.0}
    total = sum(masses.values())
    if total <= 0.0:
        return {}
    return {c: m / total for c, m in masses.items()}


class IdealThermo:
    """Deterministic Raoult's law provider over the pseudo-component slate."""

    name = "ideal"

    def vapor_pressure(self, component: str, T: float) -> float:
        if T <= 0.0:
            raise ValueError("temperature must be positive")
        tb = _tb(component)
        dh_vap = _TROUTON * tb
        exponent = -(dh_vap / _R) * (1.0 / T - 1.0 / tb)
        return min(_P_ATM * math.exp(exponent), _MAX_PSAT)

    def k_values(self, stream: Stream) -> dict[str, float]:
        P = max(stream.P, 1e-9)
        return {c: self.vapor_pressure(c, stream.T) / P for c in stream.comp}

    def heat_of_vaporization(self, stream: Stream) -> float:
        """Mass-weighted latent heat in kJ/kg from Trouton's rule.

        ``dHvap_i = 88 J/(mol K) * Tb_i``, divided by the component molecular
        weight gives kJ/kg. A screening estimate: it is good for the bulk
        hydrocarbon cuts and poor for permanent gases (H2), which carry
        negligible mass anyway.
        """
        return sum(w * _TROUTON * _tb(c) / _mw(c) for c, w in stream.comp.items())

    def flash(self, stream: Stream) -> PhaseState:
        T, P = stream.T, stream.P
        if stream.flow <= 0.0 or not stream.comp:
            return PhaseState(
                vapor=Stream(flow=0.0, T=T, P=P, comp={}),
                liquid=Stream(flow=0.0, T=T, P=P, comp=dict(stream.comp)),
                vapor_fraction=0.0,
            )

        z = _mole_fractions(stream.comp)
        k = self.k_values(stream)

        def rachford_rice(beta: float) -> float:
            return sum(z[c] * (k[c] - 1.0) / (1.0 + beta * (k[c] - 1.0)) for c in z)

        # F(beta) is monotonically decreasing, so the root test is exact.
        if rachford_rice(0.0) <= 0.0:
            beta = 0.0
        elif rachford_rice(1.0) >= 0.0:
            beta = 1.0
        else:
            lo, hi = 0.0, 1.0
            for _ in range(_RR_ITERATIONS):
                mid = 0.5 * (lo + hi)
                if rachford_rice(mid) > 0.0:
                    lo = mid
                else:
                    hi = mid
            beta = 0.5 * (lo + hi)

        if beta <= 0.0:
            return PhaseState(
                vapor=Stream(flow=0.0, T=T, P=P, comp={}),
                liquid=Stream(flow=stream.flow, T=T, P=P, comp=dict(stream.comp)),
                vapor_fraction=0.0,
            )
        if beta >= 1.0:
            return PhaseState(
                vapor=Stream(flow=stream.flow, T=T, P=P, comp=dict(stream.comp)),
                liquid=Stream(flow=0.0, T=T, P=P, comp={}),
                vapor_fraction=1.0,
            )

        x_mol = {c: z[c] / (1.0 + beta * (k[c] - 1.0)) for c in z}
        y_mol = {c: k[c] * x_mol[c] for c in z}
        x_mass = _mass_fractions(x_mol)
        y_mass = _mass_fractions(y_mol)

        # Phase split by mass: beta is molar, so weight each phase by its MW.
        mw_liquid = sum(x_mol[c] * _mw(c) for c in x_mol)
        mw_vapor = sum(y_mol[c] * _mw(c) for c in y_mol)
        vapor_mass = beta * mw_vapor
        liquid_mass = (1.0 - beta) * mw_liquid
        total_mass = vapor_mass + liquid_mass
        vapor_flow = stream.flow * vapor_mass / total_mass if total_mass > 0.0 else 0.0

        return PhaseState(
            vapor=Stream(flow=vapor_flow, T=T, P=P, comp=y_mass),
            liquid=Stream(flow=stream.flow - vapor_flow, T=T, P=P, comp=x_mass),
            vapor_fraction=beta,
        )

    def properties(self, stream: Stream) -> ThermoProperties:
        props = stream.props
        density = (stream.P * props["mw"] / (_R * stream.T)) if stream.T > 0.0 else 0.0
        return ThermoProperties(mw=props["mw"], cp=props["cp"], density=density,
                                h=self._sensible_enthalpy(stream))

    @staticmethod
    def _sensible_enthalpy(stream: Stream) -> float:
        """Ideal-liquid enthalpy (kJ/kg) relative to 298.15 K.

        Integrates each component's ``cp(T) = cp_a + cp_b (T - T_ref)``:
        ``h_i = cp_a * dT + cp_b * dT^2 / 2``, mass-weighted over the slate.
        Registered pseudo-components use the default cp slope when absent
        from the slate.
        """
        if stream.T <= 0.0 or not stream.comp:
            return 0.0
        dT = stream.T - _T_REF
        h = 0.0
        for component, w in stream.comp.items():
            props = COMPONENTS.get(component, {})
            cp_a = props.get("cp_a", 2.0)
            cp_b = props.get("cp_b", 0.0007)
            h += w * (cp_a * dT + cp_b * dT * dT / 2.0)
        return h
