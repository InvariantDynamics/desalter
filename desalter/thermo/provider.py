"""Thermodynamic provider seam (optional).

The default lumped simulator does not require a thermodynamic provider.
Units or studies that want equilibrium calculations opt in through this
protocol; nothing in the default engine path calls it, so existing runs are
unchanged.

Providers are pure functions of stream state: the same input must produce the
same output, and the input stream is never mutated. A provider is a numerical
backend only -- it owns no simulator state, no control authority, and no
evidence contracts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..core.stream import Stream


@dataclass(frozen=True)
class PhaseState:
    """Equilibrium flash result at the feed stream's T and P."""

    vapor: Stream
    liquid: Stream
    vapor_fraction: float  # molar vapor fraction in [0, 1]

    @property
    def two_phase(self) -> bool:
        return 0.0 < self.vapor_fraction < 1.0


@dataclass(frozen=True)
class ThermoProperties:
    """Intensive mixture properties at the stream's T and P.

    ``h`` is specific enthalpy in kJ/kg relative to the provider's own
    reference state (ideal: liquid at 298.15 K; NeqSim: its internal
    reference). Reference states differ between providers, so only enthalpy
    *differences* computed with the same provider are meaningful.
    """

    mw: float       # kg/kmol
    cp: float       # kJ/(kg*K)
    density: float  # kg/m3 (ideal-gas density for the ideal provider)
    h: float        # kJ/kg


@runtime_checkable
class ThermoProvider(Protocol):
    """Minimal seam a thermodynamic backend must satisfy.

    Implementations must be deterministic and must not mutate the input
    stream. ``flash`` and ``properties`` are the only capabilities the
    simulator core requires; providers may expose more (K-values, saturation
    pressures) for diagnostics.
    """

    name: str

    def flash(self, stream: Stream) -> PhaseState:
        """Isothermal-isobaric equilibrium flash at the stream's T and P."""
        ...

    def properties(self, stream: Stream) -> ThermoProperties:
        """Mixture molecular weight, heat capacity, and density."""
        ...
