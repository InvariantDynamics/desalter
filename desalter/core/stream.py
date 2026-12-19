"""Stream: flow (kg/s), T (K), P (kPa), composition (mass-frac dict).

``contaminants`` carries absolute contaminant mass flows (kg/s per
contaminant, e.g. sulfur) alongside the normalized hydrocarbon composition.
It is empty by default: streams without assay-derived feed contamination are
byte-identical to the pre-extension behavior, and unit-level per-cut
partitioning arrives with the rigorous CDU work.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .components import mix_props


@dataclass
class Stream:
    flow: float = 0.0                 # kg/s, >= 0
    T: float = 298.15                 # K
    P: float = 101.325                # kPa
    comp: dict[str, float] = field(default_factory=dict)
    contaminants: dict[str, float] = field(default_factory=dict)  # kg/s

    def __post_init__(self) -> None:
        self.flow = max(0.0, float(self.flow))
        self.comp = {k: float(v) for k, v in self.comp.items() if v > 0.0}
        self.contaminants = {k: float(v) for k, v in self.contaminants.items() if v > 0.0}
        self.normalize()

    def normalize(self) -> "Stream":
        s = sum(self.comp.values())
        if s > 0 and abs(s - 1.0) > 1e-9:
            self.comp = {k: v / s for k, v in self.comp.items()}
        return self

    def mix(self, other: "Stream") -> "Stream":
        """Mass-weighted T/comp mixing of two streams."""
        f = self.flow + other.flow
        if f <= 0.0:
            return Stream(flow=0.0, T=self.T, P=min(self.P, other.P), comp=dict(self.comp))
        comp: dict[str, float] = {}
        for src, w in ((self, self.flow / f), (other, other.flow / f)):
            for k, v in src.comp.items():
                comp[k] = comp.get(k, 0.0) + w * v
        contaminants: dict[str, float] = dict(self.contaminants)
        for k, v in other.contaminants.items():
            contaminants[k] = contaminants.get(k, 0.0) + v
        T = (self.T * self.flow + other.T * other.flow) / f
        # pressure: take the lower of the two (downstream constraint)
        return Stream(flow=f, T=T, P=min(self.P, other.P), comp=comp,
                      contaminants=contaminants)

    def copy(self, **overrides) -> "Stream":
        d = {"flow": self.flow, "T": self.T, "P": self.P, "comp": dict(self.comp),
             "contaminants": dict(self.contaminants)}
        d.update(overrides)
        return Stream(**d)

    @property
    def props(self) -> dict[str, float]:
        return mix_props(self.comp, self.T)

    def component_flow(self, name: str) -> float:
        """kg/s of a single pseudo-component."""
        return self.flow * self.comp.get(name, 0.0)
