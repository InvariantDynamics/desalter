"""Unit-level energy accounting over an engine state.

This is an offline analytical layer, like the condition-assessment replay: it
reads the current stream objects of a ``Simulation`` and a provider, and never
feeds back into unit behavior, so run artifacts are unchanged.

Definitions (per unit, at one instant):

    H(stream)   = flow * provider.properties(stream).h          [kW]
    duty_u      = sum(H over outputs) - sum(H over inputs)      [kW]

``duty_u`` is the unit's *implied* duty: positive means net heating. For
non-reactive units it equals the utility duty (furnace coil, cooler); for
reactors it lumps heat of reaction and any holdup accumulation, because the
lumped models do not separate those terms.

Closure identity (derived from the engine's wiring, exact by construction):

    sum(duty_u) = H_boundary_out - H_feeds + stream_lag + mixing_defect + residual

- ``stream_lag``: single-source input ports see the upstream unit's previous
  output (the engine resolves inputs before stepping), so this term is the
  one-step enthalpy drift; it vanishes at steady state.
- ``mixing_defect``: multi-source ports lose or gain enthalpy when
  ``Stream.mix`` averages temperatures (cp is nonlinear in T), lumped with
  the same one-step lag at those ports.
- ``residual``: pure numerical error of the accounting itself (~0).

Physical non-closure of the lumped flowsheet is therefore reported as
``stream_lag + mixing_defect`` rather than hidden in a residual.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..core.stream import Stream


def enthalpy_flow(stream: Stream, provider) -> float:
    """Enthalpy flow in kW (kg/s * kJ/kg)."""
    if stream.flow <= 0.0 or not stream.comp:
        return 0.0
    return stream.flow * provider.properties(stream).h


def equilibrium_enthalpy_flow(stream: Stream, provider,
                              T: float | None = None, P: float | None = None) -> float:
    """Enthalpy flow (kW) including the heat of vaporization at T/P.

    The equilibrium vapor fraction comes from the provider's flash. A
    provider whose ``properties`` enthalpy is single-phase (the ideal model)
    adds ``beta * heat_of_vaporization``; a rigorous provider (NeqSim)
    already returns the flashed mixture enthalpy.
    """
    s = stream if T is None and P is None else stream.copy(T=T, P=P)
    if s.flow <= 0.0 or not s.comp:
        return 0.0
    ph = provider.flash(s)
    h = provider.properties(s).h
    latent = getattr(provider, "heat_of_vaporization", None)
    if latent is not None:
        # The vapor fraction is molar; latent heat is per kg. Weight by the
        # vapor *mass* fraction so the mixture enthalpy is consistent.
        h += (ph.vapor.flow / s.flow) * latent(s)
    return s.flow * h


def heater_duty_kw(feed: Stream, T_out: float, P_out: float, provider) -> float:
    """Furnace/heater duty (kW) from the feed to an outlet T/P.

    This is the equilibrium basis the DWSIM heater records, as opposed to the
    unit-level implied duty (which nets over all products and excludes the
    column's internal reflux).
    """
    return (equilibrium_enthalpy_flow(feed, provider, T=T_out, P=P_out)
            - equilibrium_enthalpy_flow(feed, provider))


@dataclass(frozen=True)
class UnitEnergy:
    """Energy flows across one unit at one instant."""

    unit: str
    h_in: float           # kW
    h_out: float          # kW
    implied_duty: float   # kW, h_out - h_in; positive = net heating


@dataclass(frozen=True)
class FlowsheetEnergy:
    """Whole-flowsheet energy account at one instant."""

    units: tuple[UnitEnergy, ...]
    feed_in: float        # kW, boundary feed enthalpy
    boundary_out: float   # kW, unconnected output enthalpy
    stream_lag: float     # kW, one-step input lag at single-source ports
    mixing_defect: float  # kW, mixing enthalpy defect + lag at mixed ports
    residual: float       # kW, numerical identity error (~0)

    @property
    def total_duty(self) -> float:
        return sum(u.implied_duty for u in self.units)

    @property
    def non_closure(self) -> float:
        """Physical non-closure of the lumped flowsheet (kW)."""
        return self.stream_lag + self.mixing_defect


def unit_energy(unit, provider) -> UnitEnergy:
    h_in = sum(enthalpy_flow(s, provider) for s in unit.inputs.values())
    h_out = sum(enthalpy_flow(s, provider) for s in unit.outputs.values())
    return UnitEnergy(unit=unit.name, h_in=h_in, h_out=h_out,
                      implied_duty=h_out - h_in)


def flowsheet_energy(sim, provider) -> FlowsheetEnergy:
    """Account a full ``Simulation`` state against the given provider."""
    units = tuple(unit_energy(u, provider) for u in sim.units.values())

    edge_ports: dict[tuple[str, str], list[Stream]] = {}
    for su, sp, du, dp in sim.edges:
        s = sim.units[su].outputs.get(sp)
        if s is not None:
            edge_ports.setdefault((du, dp), []).append(s)

    # Boundary feed enthalpy: the stored feed-port input is what the unit
    # actually consumed this step (feed multiplier already applied by the
    # engine). A port shared with unit edges falls back to spec*multiplier.
    feed_in = 0.0
    for fname, du, dp in sim.feed_edges:
        port = (du, dp)
        stored = sim.units[du].inputs.get(dp)
        if port not in edge_ports and stored is not None:
            feed_in += enthalpy_flow(stored, provider)
            continue
        spec = sim.feed_specs[fname]
        mult = sim.feed_multiplier(sim.units[du])
        feed_in += enthalpy_flow(Stream(flow=spec.get("flow", 0.0) * mult,
                                        T=spec.get("T", 298.15),
                                        P=spec.get("P", 101.325),
                                        comp=dict(spec.get("comp", {}))),
                                 provider)

    connected = {(su, sp) for su, sp, _, _ in sim.edges}
    boundary_out = sum(
        enthalpy_flow(s, provider)
        for uname, unit in sim.units.items()
        for pname, s in unit.outputs.items()
        if (uname, pname) not in connected
    )

    stream_lag = 0.0
    mixing_defect = 0.0
    for (du, dp), srcs in edge_ports.items():
        stored = sim.units[du].inputs.get(dp)
        if stored is None:
            continue
        correction = sum(enthalpy_flow(s, provider) for s in srcs) \
            - enthalpy_flow(stored, provider)
        if len(srcs) == 1:
            stream_lag += correction
        else:
            mixing_defect += correction

    residual = sum(u.implied_duty for u in units) \
        - (boundary_out - feed_in + stream_lag + mixing_defect)
    return FlowsheetEnergy(units=units, feed_in=feed_in, boundary_out=boundary_out,
                           stream_lag=stream_lag, mixing_defect=mixing_defect,
                           residual=residual)
