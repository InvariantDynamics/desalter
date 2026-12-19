"""Boston-Sullivan inner loop: material solve, bubble-point scale, invariants."""
import pytest

from desalter.column import StageLoad, inner_loop, total_liquid_flows
from desalter.core.stream import Stream
from desalter.thermo import IdealThermo

MIX = {"NAPHTHA": 0.5, "DIESEL": 0.5}


def _neqsim():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        return NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")


def make_column(n=5, feed_stage=3, flow=100.0, T=520.0, P=250.0):
    loads = [StageLoad() for _ in range(n)]
    loads[feed_stage - 1] = StageLoad(feed=Stream(flow=flow, T=T, P=P, comp=MIX))
    vapor = [0.0] + [60.0] * (n - 1)
    temperatures = [T] * n
    pressures = [P] * n
    return temperatures, vapor, loads, pressures


def test_total_liquid_flows_balance():
    # 0.105 kg/s of naphtha is 1 mol/s (MW 105).
    loads = [StageLoad(), StageLoad(feed=Stream(flow=0.105, comp={"NAPHTHA": 1.0})),
             StageLoad(liquid_draw_mol_s=0.5)]
    vapor = [0.0, 0.3, 0.0]
    liquid = total_liquid_flows(vapor, loads)
    # Around stage 1: L1 = V2 - V1 = 0.3. Around stage 2: L2 = V3 + F - V1 = 1.0.
    assert liquid[0] == pytest.approx(0.3)
    assert liquid[1] == pytest.approx(1.0)
    with pytest.raises(ValueError):
        total_liquid_flows([0.0, 0.0], [StageLoad()])


def test_inner_loop_converges_and_normalizes():
    temperatures, vapor, loads, pressures = make_column()
    res = inner_loop(temperatures, vapor, loads, pressures, IdealThermo())
    assert res.converged
    assert res.residual <= 1e-6
    for j in range(len(res.x)):
        assert sum(res.x[j].values()) == pytest.approx(1.0)
        assert sum(res.y[j].values()) == pytest.approx(1.0)
        assert all(v >= 0.0 for v in res.x[j].values())


def test_bubble_point_closure_after_scale():
    temperatures, vapor, loads, pressures = make_column()
    provider = IdealThermo()
    res = inner_loop(temperatures, vapor, loads, pressures, provider)
    for j in range(len(res.x)):
        k = provider.k_values(Stream(flow=1.0, T=temperatures[j], P=pressures[j],
                                     comp=dict(res.x[j])))
        s = sum(k.get(c, 0.0) * v for c, v in res.x[j].items())
        assert res.k_scale[j] * s == pytest.approx(1.0)


def test_material_residual_small_on_interior_stages():
    temperatures, vapor, loads, pressures = make_column()
    res = inner_loop(temperatures, vapor, loads, pressures, IdealThermo())
    n = len(res.x)
    feed_mol = {c: 100.0 * w / (105.0 if c == "NAPHTHA" else 210.0) * 1000.0
                for c, w in MIX.items()}
    for j in range(1, n - 1):
        for c in MIX:
            balance = (res.liquid_flows_mol_s[j - 1] * res.x[j - 1].get(c, 0.0)
                       + vapor[j + 1] * res.y[j + 1].get(c, 0.0)
                       + (feed_mol[c] if j == 2 else 0.0)
                       - res.liquid_flows_mol_s[j] * res.x[j].get(c, 0.0)
                       - vapor[j] * res.y[j].get(c, 0.0))
            scale = max(res.liquid_flows_mol_s[j], vapor[j], 1e-9)
            assert abs(balance) / scale < 1e-6


def test_lighter_component_enriches_upwards():
    temperatures, vapor, loads, pressures = make_column(T=520.0)
    res = inner_loop(temperatures, vapor, loads, pressures, IdealThermo())
    # NAPHTHA is lighter than DIESEL: more of it at the top, less at the bottom.
    assert res.x[0]["NAPHTHA"] > res.x[-1]["NAPHTHA"]
    assert res.y[0]["NAPHTHA"] > res.y[-1]["NAPHTHA"]


def test_deterministic():
    temperatures, vapor, loads, pressures = make_column()
    a = inner_loop(temperatures, vapor, loads, pressures, IdealThermo())
    b = inner_loop(temperatures, vapor, loads, pressures, IdealThermo())
    assert a == b


def test_validation():
    loads = [StageLoad(feed=Stream(flow=1.0, comp={"NAPHTHA": 1.0}))]
    with pytest.raises(ValueError):
        inner_loop([], [], [], [], IdealThermo())
    with pytest.raises(ValueError):
        inner_loop([400.0], [0.0], [], [100.0], IdealThermo())
    with pytest.raises(ValueError):
        inner_loop([400.0], [0.0], [StageLoad()], [100.0], IdealThermo())  # no components


def test_neqsim_provider():
    provider = _neqsim()
    temperatures, vapor, loads, pressures = make_column()
    res = inner_loop(temperatures, vapor, loads, pressures, provider)
    assert res.iterations >= 1
    for j in range(len(res.x)):
        assert sum(res.x[j].values()) == pytest.approx(1.0)
        assert sum(res.y[j].values()) == pytest.approx(1.0)
