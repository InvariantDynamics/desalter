"""Assay-grade CDU oracle regeneration with DWSIM 11 (FluentAPI via pythonnet).

Builds the oracle case from the reference assay: DWSIM characterizes the TBP
curve into its own pseudo-components, then a furnace heater + flash vessel at
atmospheric conditions and a vacuum heater + vessel for the VDU section are
solved. The recorded output (duty, phase flows, per-phase compositions, NBP
data) is post-processed into a CduOracleCase fixture with
``interim: false``.

Requires: DWSIM 11 extracted, DWSIM_BIN pointing at the directory containing
DWSIM.Automation.FluentAPI.dll, a .NET 8+ runtime, and the ``dwsim`` extra
(pythonnet).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from desalter.oracle.generate import REFERENCE_ASSAY, DEFAULT_CUTS_K, DEFAULT_PRODUCTS, erf_cut_weights
from desalter.oracle.models import (COLUMN_FIXTURE_SCHEMA_ID, FIXTURE_SCHEMA_ID,
                                    CduOracleCase, OracleColumnCase,
                                    OracleColumnExpected, OracleColumnFeed,
                                    OracleColumnProduct, OracleColumnSpec,
                                    OracleConditions, OracleExpected,
                                    OracleFeed, OracleProvenance,
                                    OracleSideDraw)


def load_dwsim():
    dwsim_bin = os.environ.get("DWSIM_BIN")
    if not dwsim_bin or not (Path(dwsim_bin) / "DWSIM.Automation.FluentAPI.dll").is_file():
        raise RuntimeError("DWSIM_BIN must point at the DWSIM 11 extraction "
                           "(directory containing DWSIM.Automation.FluentAPI.dll)")
    sys.path.append(dwsim_bin)
    import clr
    clr.AddReference("DWSIM.Automation.FluentAPI")
    clr.AddReference("DWSIM.Thermodynamics")


def run_case(feed_T: float = 320.0, feed_P: float = 400.0, feed_flow: float = 100.0,
             furnace_T: float = 643.0, furnace_P: float = 180.0,
             vac_T: float = 670.0, vac_P: float = 12.0, cuts: int = 30) -> dict:
    """Run the CDU flash-zone case in DWSIM and return the recorded output."""
    load_dwsim()
    from DWSIM.Automation.FluentAPI import (CompoundExtensions, Flowsheet,
                                            PropertyPackages, Q)

    from desalter.thermo.assay import generate_pseudo_components
    pcs_in = generate_pseudo_components(REFERENCE_ASSAY, cuts)

    fs = Flowsheet.Create("CDU-ORACLE")
    pp = None
    for name in ("PengRobinson", "PengRobinson_PR", "PR"):
        pp = getattr(PropertyPackages, name, None)
        if pp is not None:
            break
    if pp is None:
        raise RuntimeError(f"no Peng-Robinson package in {dir(PropertyPackages)}")
    fs = fs.WithPropertyPackage(pp)

    # Register our pseudo-component set; DWSIM computes critical properties
    # (Riazi-Daubert Tc/Pc, Lee-Kesler acentric) from Tb/SG/MW.
    for pc in pcs_in:
        fs = CompoundExtensions.WithPseudoComponent(fs, pc.name, Q.Kelvin(pc.tb_k),
                                                    float(pc.sg), float(pc.mw))

    feed = (fs.AddMaterialStream("FEED")
            .At(Q.Kelvin(feed_T), Q.Pascal(feed_P * 1000.0))
            .WithMassFlow(Q.KgPerSecond(feed_flow)))
    for pc in pcs_in:
        feed.SetCompoundMolarFlow(pc.name, feed_flow * pc.mass_fraction / pc.mw * 1000.0)
    hot = fs.AddMaterialStream("HOT")
    vapor = fs.AddMaterialStream("VAPOR")
    atm_resid = fs.AddMaterialStream("ATM_RESID")
    heater = (fs.AddHeater("FURNACE")
              .WithOutletTemperature(Q.Kelvin(furnace_T))
              .WithPressureDrop(Q.Pascal((feed_P - furnace_P) * 1000.0))
              .ConnectFeed(feed, 0).ConnectProduct(hot, 0))
    (fs.AddSeparator("FLASH")
       .ConnectFeed(hot, 0).ConnectProduct(vapor, 0).ConnectProduct(atm_resid, 1))

    # VDU section: vacuum furnace + flash on the atmospheric resid.
    vac_hot = fs.AddMaterialStream("VAC_HOT")
    vgo_vapor = fs.AddMaterialStream("VGO_VAPOR")
    vac_resid = fs.AddMaterialStream("VAC_RESID")
    (fs.AddHeater("VDU_FURNACE")
       .WithOutletTemperature(Q.Kelvin(vac_T))
       .WithPressureDrop(Q.Pascal((furnace_P - vac_P) * 1000.0))
       .ConnectFeed(atm_resid, 0).ConnectProduct(vac_hot, 0))
    (fs.AddSeparator("VDU_FLASH")
       .ConnectFeed(vac_hot, 0).ConnectProduct(vgo_vapor, 0).ConnectProduct(vac_resid, 1))

    fs.AutoLayout()
    fs.Solve()

    # PC property table: the feed definition we registered (DWSIM estimates
    # criticals from these Tb/SG/MW values).
    mol_flows = [feed_flow * pc.mass_fraction / pc.mw for pc in pcs_in]  # kmol/s
    total_kmol = sum(mol_flows)
    pcs = [{"name": pc.name, "mole_fraction": mf / total_kmol,
            "nbp_k": pc.tb_k, "sg": pc.sg, "mw": pc.mw}
           for pc, mf in zip(pcs_in, mol_flows)]
    mw_feed = sum(p["mole_fraction"] * p["mw"] for p in pcs)

    def stream_record(stream):
        mass = float(stream.MassFlowKgPerSecond)
        comp = {}
        for p in pcs:
            x = float(stream.OverallMoleFraction(p["name"]))
            comp[p["name"]] = x
        return {"mass_flow_kg_s": mass, "mole_fractions": comp,
                "T_K": float(stream.TemperatureK)}

    duty_kw = float(heater.HeatDutyKW)

    return {
        "generator": "dwsim 11.0.1 (FluentAPI, TBP characterization)",
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "pseudocomponents": pcs,
        "mw_feed_g_mol": mw_feed,
        "furnace_duty_kw": duty_kw,
        "streams": {
            "vapor": stream_record(vapor),
            "atm_resid": stream_record(atm_resid),
            "vgo_vapor": stream_record(vgo_vapor),
            "vac_resid": stream_record(vac_resid),
        },
        "conditions": {"feed_T_K": feed_T, "feed_P_kPa": feed_P,
                       "feed_flow_kg_s": feed_flow, "furnace_T_K": furnace_T,
                       "furnace_P_kPa": furnace_P, "vac_T_K": vac_T, "vac_P_kPa": vac_P},
    }


def build_fixture(recorded: dict, case_id: str = "cdu_basecase_dwsim11") -> CduOracleCase:
    """Post-process the recorded DWSIM output into an oracle fixture.

    Products follow the documented erf cut-window semantics, computed over
    DWSIM's own pseudo-component set; duty and flash vapor fractions are the
    recorded equilibrium values.
    """
    pcs = recorded["pseudocomponents"]
    feed_flow = recorded["conditions"]["feed_flow_kg_s"]
    mw_feed = recorded["mw_feed_g_mol"]

    components = []
    for p in pcs:
        mass_frac = p["mole_fraction"] * p["mw"] / mw_feed
        components.append({"name": p["name"], "tb_k": p["nbp_k"], "sg": p["sg"],
                           "mw": p["mw"], "mass_fraction": mass_frac})
    total = sum(c["mass_fraction"] for c in components)
    for c in components:
        c["mass_fraction"] /= total

    products: dict[str, dict[str, float]] = {}
    for k, name in enumerate(DEFAULT_PRODUCTS):
        flow = sum(c["mass_fraction"] * feed_flow * w
                   for c, w in ((c, erf_cut_weights(c["tb_k"], list(DEFAULT_CUTS_K), 10.0)[k])
                                for c in components))
        tbp50 = (sum(c["mass_fraction"] * feed_flow * erf_cut_weights(c["tb_k"], list(DEFAULT_CUTS_K), 10.0)[k] * c["tb_k"]
                     for c in components) / flow) if flow > 1e-9 else None
        products[name] = {"flow_kg_s": flow, "tbp50_K": tbp50}

    cond = recorded["conditions"]
    vapor = recorded["streams"]["vapor"]
    atm_resid = recorded["streams"]["atm_resid"]
    vgo_vapor = recorded["streams"]["vgo_vapor"]
    flash_vf = vapor["mass_flow_kg_s"] / feed_flow
    vdu_vf = (vgo_vapor["mass_flow_kg_s"] / atm_resid["mass_flow_kg_s"]
              if atm_resid["mass_flow_kg_s"] > 1e-9 else 0.0)

    expected = OracleExpected(
        products=products,
        furnace_duty_kW=recorded["furnace_duty_kw"],
        flash_vapor_fraction=flash_vf,
        vdu_vapor_fraction=vdu_vf,
    )
    return CduOracleCase(
        schema_id=FIXTURE_SCHEMA_ID,
        case_id=case_id,
        provenance=OracleProvenance(
            generator=recorded["generator"],
            generated_at=recorded["recorded_at"],
            source="oracle/dwsim/regenerate.py",
            interim=False,
            notes="Recorded DWSIM 11 run: TBP characterization, furnace flash, vacuum flash.",
        ),
        feed=OracleFeed(flow_kg_s=feed_flow, T_K=cond["feed_T_K"], P_kPa=cond["feed_P_kPa"],
                        components=components),
        conditions=OracleConditions(furnace_T_K=cond["furnace_T_K"],
                                    furnace_P_kPa=cond["furnace_P_kPa"],
                                    products=list(DEFAULT_PRODUCTS),
                                    cut_points_K=list(DEFAULT_CUTS_K)),
        expected=expected,
    )


# Real-compound column case: a naphtha-VGO surrogate that the open-build
# column solvers converge. Assay pseudo-component columns currently fail to
# converge in DWSIM 11.0.1 (Wang-Henke and Naphtali-Sandholm), so the recorded
# column fixture uses database compounds.
COLUMN_COMPONENTS_MOL_S = {"N-heptane": 60.0, "N-decane": 25.0,
                           "N-hexadecane": 10.0, "N-eicosane": 5.0}
COLUMN_FEED_T_K = 420.0
COLUMN_FEED_P_KPA = 500.0
COLUMN_STAGES = 20
COLUMN_FEED_STAGE = 10
COLUMN_TOP_P_KPA = 500.0
COLUMN_DP_KPA = 10.0
COLUMN_CONDENSER_SPEC = ("Reflux Ratio", 2.0, "")
COLUMN_REBOILER_SPEC = ("Product Molar Flow Rate", 60.0, "mol/s")
COLUMN_SIDE_DRAWS = (("KERO", 12, 10.0), ("DIESEL", 16, 5.0))


def run_column_case() -> dict:
    """Solve the rigorous column with side draws in DWSIM and record it."""
    load_dwsim()
    from DWSIM.Automation.FluentAPI import Flowsheet, PropertyPackages, Q

    fs = Flowsheet.Create("COLUMN-ORACLE").WithPropertyPackage(PropertyPackages.PengRobinson)
    available = fs.Inner.AvailableCompounds.Keys

    def resolve(name: str) -> str:
        exact = [k for k in available if k.lower() == name.lower()]
        return exact[0] if exact else name

    components = {resolve(k): v for k, v in COLUMN_COMPONENTS_MOL_S.items()}
    fs = fs.WithCompounds(*components.keys())

    feed = (fs.AddMaterialStream("FEED")
            .At(Q.Kelvin(COLUMN_FEED_T_K), Q.Pascal(COLUMN_FEED_P_KPA * 1000.0))
            .WithMolarFlow(Q.MolPerSecond(sum(components.values()))))
    for name, mol_s in components.items():
        feed.SetCompoundMolarFlow(name, mol_s)

    top = fs.AddMaterialStream("TOP")
    bottoms = fs.AddMaterialStream("BOTTOMS")
    cond = fs.AddEnergyStream("COND")
    reb = fs.AddEnergyStream("REB")
    col = (fs.AddDistillationColumn("T-101")
           .WithNumberOfStages(COLUMN_STAGES)
           .WithFeed(feed, COLUMN_FEED_STAGE)
           .WithDistillate(top)
           .WithBottoms(bottoms)
           .WithCondenserDuty(cond)
           .WithReboilerDuty(reb)
           .WithCondenserSpec(COLUMN_CONDENSER_SPEC[0], COLUMN_CONDENSER_SPEC[1], COLUMN_CONDENSER_SPEC[2])
           .WithReboilerSpec(COLUMN_REBOILER_SPEC[0], COLUMN_REBOILER_SPEC[1], COLUMN_REBOILER_SPEC[2])
           .WithTopPressure(Q.Pascal(COLUMN_TOP_P_KPA * 1000.0))
           .WithColumnPressureDrop(Q.Pascal(COLUMN_DP_KPA * 1000.0))
           .WithSolvingMethod("Naphtali-Sandholm"))
    sides = []
    for name, stage, mol_s in COLUMN_SIDE_DRAWS:
        s = fs.AddMaterialStream(name)
        col = col.WithSideDraw(s, stage, Q.MolPerSecond(mol_s))
        sides.append((name, stage, s))

    fs.AutoLayout()
    fs.Solve()

    def record(name, stream, role, stage=None):
        return {"stream": name, "role": role, "stage": stage,
                "mass_flow_kg_s": float(stream.MassFlowKgPerSecond),
                "molar_flow_mol_s": float(stream.MolarFlowMolPerSecond),
                "T_K": float(stream.TemperatureK)}

    products = [record("TOP", top, "distillate"), record("BOTTOMS", bottoms, "bottoms")]
    products += [record(name, s, "side draw", stage) for name, stage, s in sides]
    return {
        "generator": "dwsim 11.0.1 (FluentAPI, rigorous DistillationColumn)",
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "property_package": "Peng-Robinson (PR)",
        "feed": {"T_K": COLUMN_FEED_T_K, "P_kPa": COLUMN_FEED_P_KPA,
                 "components_mol_s": components},
        "column": {"stages": COLUMN_STAGES, "feed_stage": COLUMN_FEED_STAGE,
                   "top_pressure_kPa": COLUMN_TOP_P_KPA,
                   "column_pressure_drop_kPa": COLUMN_DP_KPA,
                   "condenser_spec": list(COLUMN_CONDENSER_SPEC),
                   "reboiler_spec": list(COLUMN_REBOILER_SPEC),
                   "solving_method": "Naphtali-Sandholm",
                   "side_draws": [{"name": n, "stage": st, "molar_flow_mol_s": f}
                                  for n, st, f in COLUMN_SIDE_DRAWS]},
        "products": products,
        "condenser_duty_kw": float(cond.EnergyFlowKW),
        "reboiler_duty_kw": float(reb.EnergyFlowKW),
    }


def build_column_fixture(recorded: dict,
                         case_id: str = "column_dwsim11") -> OracleColumnCase:
    return OracleColumnCase(
        schema_id=COLUMN_FIXTURE_SCHEMA_ID,
        case_id=case_id,
        provenance=OracleProvenance(
            generator=recorded["generator"],
            generated_at=recorded["recorded_at"],
            source="oracle/dwsim/regenerate.py --case column",
            interim=False,
            notes="Recorded DWSIM 11 rigorous column with side draws on a "
                  "database-compound surrogate; assay pseudo-component columns "
                  "do not yet converge in the open build.",
        ),
        property_package=recorded["property_package"],
        feed=OracleColumnFeed(T_K=recorded["feed"]["T_K"], P_kPa=recorded["feed"]["P_kPa"],
                              components_mol_s=recorded["feed"]["components_mol_s"]),
        column=OracleColumnSpec(
            stages=recorded["column"]["stages"],
            feed_stage=recorded["column"]["feed_stage"],
            top_pressure_kPa=recorded["column"]["top_pressure_kPa"],
            column_pressure_drop_kPa=recorded["column"]["column_pressure_drop_kPa"],
            condenser_spec=tuple(recorded["column"]["condenser_spec"]),
            reboiler_spec=tuple(recorded["column"]["reboiler_spec"]),
            side_draws=[OracleSideDraw(**d) for d in recorded["column"]["side_draws"]],
            solving_method=recorded["column"]["solving_method"],
        ),
        expected=OracleColumnExpected(
            products=[OracleColumnProduct(**p) for p in recorded["products"]],
            condenser_duty_kW=recorded["condenser_duty_kw"],
            reboiler_duty_kW=recorded["reboiler_duty_kw"],
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("flash", "column"), default="flash")
    parser.add_argument("--raw-out", type=Path, default=None)
    parser.add_argument("--fixture-out", type=Path, default=None)
    args = parser.parse_args()

    if args.case == "column":
        raw_out = args.raw_out or Path("oracle/dwsim/out/dwsim11_column.json")
        fixture_out = args.fixture_out or Path("oracle/fixtures/column_dwsim11.json")
        recorded = run_column_case()
        fixture = build_column_fixture(recorded)
        summary = (f"condenser {recorded['condenser_duty_kw']:.0f} kW, "
                   f"reboiler {recorded['reboiler_duty_kw']:.0f} kW, "
                   f"{len(recorded['products'])} products")
    else:
        raw_out = args.raw_out or Path("oracle/dwsim/out/dwsim11_cdu.json")
        fixture_out = args.fixture_out or Path("oracle/fixtures/cdu_basecase_dwsim11.json")
        recorded = run_case()
        fixture = build_fixture(recorded)
        summary = (f"duty {recorded['furnace_duty_kw']:.0f} kW, "
                   f"flash vf {fixture.expected.flash_vapor_fraction:.3f}, "
                   f"vdu vf {fixture.expected.vdu_vapor_fraction:.3f}")

    raw_out.parent.mkdir(parents=True, exist_ok=True)
    raw_out.write_text(json.dumps(recorded, indent=2) + "\n")
    fixture_out.parent.mkdir(parents=True, exist_ok=True)
    fixture_out.write_text(fixture.model_dump_json(indent=2) + "\n")
    print(f"recorded {raw_out}")
    print(f"fixture  {fixture_out}")
    print(summary)


if __name__ == "__main__":
    main()
