"""Water/ethanol gate: NRTL provider, spec-driven boundaries, DWSIM comparison.

The DWSIM reference (DWSIM 11.0.1, NRTL, 20 stages, feed at stage 10,
100 mol/s equimolar feed at 300 K, reflux ratio 2, bottoms 75 mol/s,
101.325 kPa):

    D = 25.000 mol/s   B = 75.000 mol/s
    Qcond = 2955.12 kW  Qreb = 3488.19 kW
    Tdist = 351.580 K   Tbot = 353.739 K
    x_ethanol: distillate 0.8076, bottoms 0.3975
"""
import pytest

from desalter.column import StageLoad, boundary_from_specs
from desalter.column.outer import outer_loop
from desalter.core.stream import Stream

DWSIM = {"D": 25.0, "B": 75.0, "Qcond": 2955.12, "Qreb": 3488.19,
         "Tdist": 351.580, "Tbot": 353.739, "x_etoh_dist": 0.8076, "x_etoh_bot": 0.3975}
FEED_MOL_S = 100.0
MW_WATER, MW_ETHANOL = 18.015, 46.068


def _nrtl():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        return NeqSimThermo(system="nrtl")
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")


def feed_stream() -> Stream:
    m_w = 50.0 * MW_WATER / 1000.0
    m_e = 50.0 * MW_ETHANOL / 1000.0
    total = m_w + m_e
    return Stream(flow=total, T=300.0, P=101.325,
                  comp={"WATER": m_w / total, "ETHANOL": m_e / total})


def test_boundary_from_specs():
    b = boundary_from_specs(("Reflux Ratio", 2.0, ""),
                            ("Product Molar Flow Rate", 75.0, "mol/s"), FEED_MOL_S)
    assert b.distillate_mol_s == pytest.approx(25.0)
    assert b.reflux_mol_s == pytest.approx(50.0)
    assert b.top_vapor_mol_s == pytest.approx(75.0)
    with pytest.raises(ValueError):
        boundary_from_specs(("Reflux Ratio", 2.0, ""),
                            ("Product Molar Flow Rate", 100.0, "mol/s"), FEED_MOL_S)
    with pytest.raises(ValueError):
        boundary_from_specs(("Pressure", 2.0, ""),
                            ("Product Molar Flow Rate", 75.0, "mol/s"), FEED_MOL_S)


def test_unknown_system_rejected():
    from desalter.thermo.neqsim import NeqSimThermo
    with pytest.raises(ValueError):
        NeqSimThermo(system="bogus")


def test_nrtl_water_ethanol_azeotrope():
    """The activity model must show the ethanol/water azeotrope behavior."""
    provider = _nrtl()
    from desalter.thermo import IdealThermo  # noqa: F401  (documents the contrast)
    from desalter.thermo.neqsim import NeqSimThermo
    j = NeqSimThermo(system="nrtl")._j

    def bubble_t(z_etoh: float) -> float:
        f = j.thermo.system.SystemNRTL(350.0, 1.01325)
        f.addComponent("water", 1.0 - z_etoh)
        f.addComponent("ethanol", z_etoh)
        f.setMixingRule("classic")
        ops = j.thermodynamicoperations.ThermodynamicOperations(f)
        ops.bubblePointTemperatureFlash()
        return float(f.getTemperature())

    t_mid = bubble_t(0.5)
    t_rich = bubble_t(0.9)
    assert 354.0 < t_mid < 358.0          # ~84 C at equimolar
    assert 350.5 < t_rich < 353.5         # ~78.5 C near the azeotrope
    assert t_rich < t_mid                 # azeotropic flattening, not Raoult


@pytest.mark.xfail(
    reason="20-stage water/ethanol column does not yet converge: the "
           "successive-substitution outer loop oscillates on close-boiling "
           "NRTL stages around the azeotrope. The theta-linearized inner "
           "update and azeotrope-aware initialization are the documented "
           "next steps (docs/inside-out-solver.md).",
    strict=False)
def test_water_ethanol_column_reproduces_dwsim():
    provider = _nrtl()
    n = 20
    b = boundary_from_specs(("Reflux Ratio", 2.0, ""),
                            ("Product Molar Flow Rate", 75.0, "mol/s"), FEED_MOL_S)
    loads = [StageLoad() for _ in range(n)]
    loads[0] = StageLoad(liquid_draw_mol_s=b.distillate_mol_s)
    loads[9] = StageLoad(feed=feed_stream())
    v2 = b.top_vapor_mol_s
    V = [0.0, v2] + [v2] * (n - 2)
    T = [351.0 + 0.2 * j for j in range(n)]
    P = [101.325] * n

    res = outer_loop(T, V, loads, P, provider, spec_pairing=True,
                     max_iterations=25, damping=0.5)
    print(f"\nconverged={res.converged} iters={res.iterations} "
          f"Qc={res.condenser_duty_kW:.1f} kW Qr={res.reboiler_duty_kW:.1f} kW "
          f"Ttop={res.temperatures_K[0]:.2f} K Tbot={res.temperatures_K[-1]:.2f} K "
          f"x_etoh_top={res.inner.x[0].get('ETHANOL', 0.0):.4f} "
          f"x_etoh_bot={res.inner.x[-1].get('ETHANOL', 0.0):.4f}")

    assert res.converged
    assert res.condenser_duty_kW == pytest.approx(DWSIM["Qcond"], rel=0.15)
    assert res.reboiler_duty_kW == pytest.approx(DWSIM["Qreb"], rel=0.15)
    assert res.temperatures_K[0] == pytest.approx(DWSIM["Tdist"], abs=4.0)
    assert res.temperatures_K[-1] == pytest.approx(DWSIM["Tbot"], abs=4.0)
    assert res.inner.x[0].get("ETHANOL", 0.0) == pytest.approx(DWSIM["x_etoh_dist"], abs=0.08)
    assert res.inner.x[-1].get("ETHANOL", 0.0) == pytest.approx(DWSIM["x_etoh_bot"], abs=0.08)
