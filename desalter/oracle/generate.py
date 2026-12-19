"""Interim CDU oracle fixture generator.

Uses the documented DWSIM Shortcut CDU cut-weight formula: each feed
pseudo-component is distributed over product TBP windows by a Gaussian (erf)
overlap of width ``sigma`` around each cut point,

    w(c -> k) = 0.5 * (erf((Tb_c - T_{k-1}) / (sigma*sqrt(2)))
                       - erf((Tb_c - T_k) / (sigma*sqrt(2))))

so the expected product flows are the TBP-window assignment of the
characterized feed. Furnace duty is the ideal sensible-heat duty between the
feed and furnace temperatures (screening approximation).

This generator exists so the harness runs end-to-end before a real DWSIM
automation run is recorded. Fixtures it writes carry ``interim: true`` and
must be replaced by DWSIM-generated values (``oracle/dwsim/``) for validation
claims.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import UTC, datetime
from pathlib import Path

from ..thermo import IdealThermo
from ..thermo.assay import (CrudeAssay, DistillationPoint,
                            generate_pseudo_components)
from ..thermo.energy import enthalpy_flow
from .models import (FIXTURE_SCHEMA_ID, CduOracleCase, OracleConditions,
                     OracleExpected, OracleFeed, OracleProvenance,
                     OraclePseudoComponent)

DEFAULT_PRODUCTS = ["lpg", "naphtha", "kerosene", "diesel", "lvgo", "hvgo", "resid"]
DEFAULT_CUTS_K = [340.0, 460.0, 540.0, 650.0, 720.0, 810.0]

# Reference mid crude: whole-crude TBP curve, API 31.5, 1.2 wt% sulfur.
REFERENCE_ASSAY = CrudeAssay(
    name="reference-mid-crude",
    api_gravity=31.5,
    sulfur_wt_pct=1.2,
    tbp=[
        DistillationPoint(temperature_k=320.0, cumulative_mass_pct=2.0),
        DistillationPoint(temperature_k=380.0, cumulative_mass_pct=10.0),
        DistillationPoint(temperature_k=450.0, cumulative_mass_pct=25.0),
        DistillationPoint(temperature_k=520.0, cumulative_mass_pct=40.0),
        DistillationPoint(temperature_k=600.0, cumulative_mass_pct=55.0),
        DistillationPoint(temperature_k=700.0, cumulative_mass_pct=70.0),
        DistillationPoint(temperature_k=800.0, cumulative_mass_pct=82.0),
        DistillationPoint(temperature_k=900.0, cumulative_mass_pct=92.0),
        DistillationPoint(temperature_k=1000.0, cumulative_mass_pct=100.0),
    ],
)


def erf_cut_weights(tb_k: float, cut_points: list[float], sigma: float) -> list[float]:
    """Mass weights of one component across the product windows."""
    def cdf(x: float) -> float:
        return 0.5 * (1.0 + math.erf(x / (sigma * math.sqrt(2.0))))

    edges = [float("-inf"), *cut_points, float("inf")]
    weights: list[float] = []
    for lo, hi in zip(edges, edges[1:]):
        hi_term = cdf(tb_k - hi) if math.isfinite(hi) else 0.0
        lo_term = cdf(tb_k - lo) if math.isfinite(lo) else 1.0
        weights.append(lo_term - hi_term)
    return weights


def generate_case(case_id: str = "cdu_basecase_v1",
                  n_cuts: int = 30,
                  feed_flow: float = 100.0,
                  feed_T: float = 320.0,
                  feed_P: float = 400.0,
                  furnace_T: float = 643.0,
                  furnace_P: float = 180.0) -> CduOracleCase:
    pcs = generate_pseudo_components(REFERENCE_ASSAY, n_cuts)
    components = [OraclePseudoComponent(name=pc.name, tb_k=pc.tb_k, sg=pc.sg,
                                        mw=pc.mw, mass_fraction=pc.mass_fraction)
                  for pc in pcs]

    weights = [erf_cut_weights(pc.tb_k, DEFAULT_CUTS_K, 10.0) for pc in pcs]
    products: dict[str, dict[str, float]] = {}
    for k, name in enumerate(DEFAULT_PRODUCTS):
        flow = sum(pc.mass_fraction * feed_flow * w[k] for pc, w in zip(pcs, weights))
        tbp50 = (sum(pc.mass_fraction * feed_flow * w[k] * pc.tb_k
                     for pc, w in zip(pcs, weights)) / flow) if flow > 1e-9 else None
        products[name] = {"flow_kg_s": flow, "tbp50_K": tbp50}

    # Ideal sensible-heat duty feed -> furnace outlet (screening duty).
    from ..core.stream import Stream
    feed_stream = Stream(flow=feed_flow, T=feed_T, P=feed_P,
                         comp={pc.name: pc.mass_fraction for pc in pcs})
    thermo = IdealThermo()
    duty = (enthalpy_flow(feed_stream.copy(T=furnace_T), thermo)
            - enthalpy_flow(feed_stream, thermo))

    return CduOracleCase(
        schema_id=FIXTURE_SCHEMA_ID,
        case_id=case_id,
        provenance=OracleProvenance(
            generator="shortcut-cdu-erf-formula (DWSIM-documented)",
            generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
            source="desalter/oracle/generate.py",
            interim=True,
            notes="Replace with a recorded DWSIM run via oracle/dwsim/ before validation claims.",
        ),
        feed=OracleFeed(flow_kg_s=feed_flow, T_K=feed_T, P_kPa=feed_P, components=components),
        conditions=OracleConditions(furnace_T_K=furnace_T, furnace_P_kPa=furnace_P,
                                    products=list(DEFAULT_PRODUCTS),
                                    cut_points_K=list(DEFAULT_CUTS_K)),
        expected=OracleExpected(products=products, furnace_duty_kW=duty),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path,
                        default=Path("oracle/fixtures/cdu_basecase_v1.json"))
    args = parser.parse_args()
    case = generate_case()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(case.model_dump(mode="json"), indent=2) + "\n")
    print(f"wrote {args.out} ({case.case_id}, {len(case.feed.components)} components)")


if __name__ == "__main__":
    main()
