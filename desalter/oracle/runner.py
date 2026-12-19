"""Lumped baseline runner: the existing sharp-cut CrudeUnit against a fixture.

Pseudo-components are mapped onto the fixed slate by nearest normal boiling
point (the only view the lumped model has), then stepped once: the CrudeUnit
is algebraic in its feed, so one step is the settled answer. The implied
furnace duty comes from the energy accounting layer.
"""
from __future__ import annotations

from ..core.components import COMPONENTS
from ..core.stream import Stream
from ..thermo import IdealThermo
from ..thermo.assay import CRUDE_SLATE
from ..thermo.energy import unit_energy
from ..units.cdu import CrudeUnit
from .compare import ProductResult
from .models import CduOracleCase

_SLATE_TB: dict[str, float] = {c: COMPONENTS[c]["tb"] for c in CRUDE_SLATE}


def nearest_slate_component(tb_k: float) -> str:
    return min(_SLATE_TB, key=lambda name: abs(_SLATE_TB[name] - tb_k))


def run_lumped_cdu(case: CduOracleCase) -> tuple[dict[str, ProductResult], float]:
    """Run the existing lumped CrudeUnit on the oracle feed."""
    comp: dict[str, float] = {}
    for pc in case.feed.components:
        slate = nearest_slate_component(pc.tb_k)
        comp[slate] = comp.get(slate, 0.0) + pc.mass_fraction

    feed = Stream(flow=case.feed.flow_kg_s, T=case.feed.T_K, P=case.feed.P_kPa, comp=comp)
    unit = CrudeUnit("CDU_ORACLE", {"seed": 0, "feed_valve": 100.0})
    unit.register_io({"feed": feed}, {p: Stream() for p in CrudeUnit.PORTS})
    unit.step(1.0, 0.0)

    results: dict[str, ProductResult] = {}
    for port, stream in unit.outputs.items():
        if stream.flow > 0.0 and stream.comp:
            tbp50 = sum(COMPONENTS[c]["tb"] * w for c, w in stream.comp.items())
            results[port] = ProductResult(flow_kg_s=stream.flow, tbp50_K=tbp50)
        else:
            results[port] = ProductResult(flow_kg_s=0.0)

    duty = unit_energy(unit, IdealThermo()).implied_duty
    return results, duty
