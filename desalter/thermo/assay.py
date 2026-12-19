"""Crude assay model and pseudo-component characterization.

An assay is a cumulative TBP distillation curve plus bulk gravity, sulfur,
and H2S. Characterization maps that curve onto the simulator's crude slate by
cutting it at the midpoints between adjacent pseudo-component normal boiling
points, so the result is directly usable as a ``Stream`` composition.

This is a screening characterization: linear TBP interpolation, a fixed
slate, and no equilibrium or contaminant partitioning. The rigorous path
(NeqSim/DWSIM assay managers with pseudo-component property generation)
replaces it behind the same interface later.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.components import COMPONENTS
from ..core.stream import Stream

# Crude-relevant subset of the slate, ordered light -> heavy.
CRUDE_SLATE: tuple[str, ...] = ("LPG", "NAPHTHA", "KEROSENE", "DIESEL", "VGO", "RESID")
H2S_COMPONENT: str = "H2S"

_DEFAULT_TB = 500.0  # K, matches core.components._DEFAULT


def specific_gravity(api_gravity: float) -> float:
    """API gravity -> specific gravity at 60 degF."""
    return 141.5 / (131.5 + api_gravity)


def api_from_specific_gravity(sg: float) -> float:
    """Specific gravity at 60 degF -> API gravity."""
    if sg <= 0.0:
        raise ValueError("specific gravity must be positive")
    return 141.5 / sg - 131.5


def mean_molecular_weight(tb_k: float, sg: float) -> float:
    """Riazi-Daubert (1987) molecular weight of a petroleum fraction.

    ``MW = 42.965 * exp(2.097e-4*Tb - 7.78712*SG + 2.08476e-3*Tb*SG)
    * Tb^1.26007 * SG^4.98308`` with Tb in K. The API recommends this extended
    form for MW 70-700, Tb 300-850 K, and API 14-93; values outside that range
    are extrapolations, not validated estimates.
    """
    if tb_k <= 0.0 or sg <= 0.0:
        raise ValueError("boiling point and specific gravity must be positive")
    return (42.965 * math.exp(2.097e-4 * tb_k - 7.78712 * sg + 2.08476e-3 * tb_k * sg)
            * tb_k ** 1.26007 * sg ** 4.98308)


def watson_k(tb_k: float, sg: float) -> float:
    """UOP/Watson characterization factor: ``K = (1.8 * Tb_K)^(1/3) / SG``."""
    if tb_k <= 0.0 or sg <= 0.0:
        raise ValueError("boiling point and specific gravity must be positive")
    return (1.8 * tb_k) ** (1.0 / 3.0) / sg


def specific_gravity_from_watson_k(tb_k: float, k: float) -> float:
    """Specific gravity of a cut at ``tb_k`` under a constant Watson K."""
    if tb_k <= 0.0 or k <= 0.0:
        raise ValueError("boiling point and Watson K must be positive")
    return (1.8 * tb_k) ** (1.0 / 3.0) / k


@dataclass(frozen=True)
class PseudoComponent:
    """One characterized cut of a crude assay.

    ``name`` is deterministic from the boiling point (``PC_480K``); the
    property registry (``desalter.thermo.registry``) resolves the rest.
    """

    name: str
    tb_k: float
    sg: float
    mw: float
    mass_fraction: float


def generate_pseudo_components(assay: CrudeAssay,
                               n_cuts: int = 30) -> tuple[PseudoComponent, ...]:
    """Equal-mass characterization cuts with constant Watson K gravity.

    The bulk Watson K is anchored at the assay's 50 % boiling point and bulk
    specific gravity, so the cut at T50 reproduces the reported gravity
    exactly. Each cut's gravity follows ``SG_i = (1.8 Tb_i)^(1/3) / K`` and its
    molecular weight comes from Riazi-Daubert. This is the standard screening
    assumption when an assay reports bulk gravity without a per-cut gravity
    curve; a per-cut gravity profile replaces it later.
    """
    if not 2 <= n_cuts <= 200:
        raise ValueError("n_cuts must be from 2 to 200")
    k = watson_k(assay.temperature_at(50.0), assay.specific_gravity)
    pcs: list[PseudoComponent] = []
    for i in range(n_cuts):
        tb = assay.temperature_at((i + 0.5) * 100.0 / n_cuts)
        sg = specific_gravity_from_watson_k(tb, k)
        pcs.append(PseudoComponent(name=f"PC_{tb:.0f}K", tb_k=tb, sg=sg,
                                   mw=mean_molecular_weight(tb, sg),
                                   mass_fraction=1.0 / n_cuts))
    return tuple(pcs)


class DistillationPoint(BaseModel):
    """One point on a cumulative TBP curve."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    temperature_k: float = Field(gt=0.0)
    cumulative_mass_pct: float = Field(ge=0.0, le=100.0)


class CrudeAssay(BaseModel):
    """A crude assay: bulk quality plus a cumulative TBP curve."""

    model_config = ConfigDict(extra="forbid")

    name: str = "crude"
    api_gravity: float = Field(gt=-10.0, lt=120.0)
    sulfur_wt_pct: float = Field(default=0.0, ge=0.0, le=10.0)
    h2s_wt_pct: float = Field(default=0.0, ge=0.0, le=5.0)
    tbp: list[DistillationPoint] = Field(min_length=2)

    @model_validator(mode="after")
    def _monotonic_tbp(self) -> "CrudeAssay":
        temps = [p.temperature_k for p in self.tbp]
        masses = [p.cumulative_mass_pct for p in self.tbp]
        if any(b <= a for a, b in zip(temps, temps[1:])):
            raise ValueError("TBP temperatures must be strictly increasing")
        if any(b <= a for a, b in zip(masses, masses[1:])):
            raise ValueError("TBP cumulative mass percentages must be strictly increasing")
        return self

    @property
    def specific_gravity(self) -> float:
        return specific_gravity(self.api_gravity)

    @property
    def mean_mw(self) -> float:
        """Riazi-Daubert estimate at the 50 % boiling point."""
        return mean_molecular_weight(self.temperature_at(50.0), self.specific_gravity)

    def temperature_at(self, mass_pct: float) -> float:
        """TBP temperature at a cumulative mass percentage, clamped to the curve."""
        return _interp(mass_pct,
                       [p.cumulative_mass_pct for p in self.tbp],
                       [p.temperature_k for p in self.tbp])

    def mass_at(self, temperature_k: float) -> float:
        """Cumulative mass percentage at a temperature, clamped to the curve."""
        return _interp(temperature_k,
                       [p.temperature_k for p in self.tbp],
                       [p.cumulative_mass_pct for p in self.tbp])


@dataclass(frozen=True)
class AssaySplit:
    """Assay mapped onto the simulator slate."""

    composition: dict[str, float]   # mass fractions, sum 1
    cut_points_k: tuple[float, ...]
    api_gravity: float
    sulfur_wt_pct: float           # metadata only: Stream has no sulfur vector

    def stream(self, flow: float, T: float = 298.15, P: float = 101.325) -> Stream:
        """Build a simulator stream from the characterized composition."""
        return Stream(flow=flow, T=T, P=P, comp=dict(self.composition),
                      contaminants=self.contaminant_flows(flow))

    def contaminant_flows(self, flow: float) -> dict[str, float]:
        """Total contaminant mass flows (kg/s) for a feed of ``flow`` kg/s.

        Sulfur is tracked as total S, which overlaps with any H2S sulfur also
        present in the hydrocarbon composition; that overlap is a documented
        screening simplification until units partition contaminants per cut.
        """
        flows: dict[str, float] = {}
        if self.sulfur_wt_pct > 0.0:
            flows["S"] = flow * self.sulfur_wt_pct / 100.0
        return flows


def default_cut_points(slate: Sequence[str] = CRUDE_SLATE) -> tuple[float, ...]:
    """Cut boundaries at the midpoints of adjacent pseudo-component Tb values."""
    tb = [COMPONENTS.get(c, {}).get("tb", _DEFAULT_TB) for c in slate]
    return tuple(0.5 * (a + b) for a, b in zip(tb, tb[1:]))


def characterize(assay: CrudeAssay, cut_points_k: Sequence[float] | None = None,
                 slate: Sequence[str] = CRUDE_SLATE) -> AssaySplit:
    """Map an assay onto ``slate`` by mass between consecutive cut points.

    H2S is not a TBP cut: when ``assay.h2s_wt_pct`` is set it is carved out of
    the slate fractions as the light-end contaminant.
    """
    cuts = tuple(cut_points_k) if cut_points_k is not None else default_cut_points(slate)
    if len(cuts) != len(slate) - 1:
        raise ValueError(f"expected {len(slate) - 1} cut points for {len(slate)} components, "
                         f"got {len(cuts)}")
    if any(b <= a for a, b in zip(cuts, cuts[1:])):
        raise ValueError("cut points must be strictly increasing")

    edges = [0.0, *(assay.mass_at(c) for c in cuts), 100.0]
    masses = [max(0.0, hi - lo) for lo, hi in zip(edges, edges[1:])]
    total = sum(masses)
    if total <= 0.0:
        raise ValueError("assay produced no mass on the slate")
    comp = {c: m / total for c, m in zip(slate, masses) if m > 0.0}

    h2s = assay.h2s_wt_pct / 100.0
    if h2s > 0.0:
        comp = {c: w * (1.0 - h2s) for c, w in comp.items()}
        comp[H2S_COMPONENT] = h2s

    return AssaySplit(composition=comp, cut_points_k=cuts,
                      api_gravity=assay.api_gravity,
                      sulfur_wt_pct=assay.sulfur_wt_pct)


def _interp(x: float, xs: Sequence[float], ys: Sequence[float]) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            span = xs[i] - xs[i - 1]
            if span <= 0.0:
                return ys[i]
            f = (x - xs[i - 1]) / span
            return ys[i - 1] + f * (ys[i] - ys[i - 1])
    return ys[-1]
