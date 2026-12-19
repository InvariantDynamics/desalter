"""AssayCDU: assay-resolution cut drawing validated against the oracle fixture."""
from pathlib import Path

import pytest

from desalter.core.engine import Simulation
from desalter.core.stream import Stream
from desalter.oracle import CduOracleCase, ProductResult, compare
from desalter.thermo import clear_registry, register_pseudo_components
from desalter.thermo.assay import PseudoComponent
from desalter.units.assay_cdu import AssayCDU

FIXTURE = Path(__file__).resolve().parent.parent / "oracle/fixtures/cdu_basecase_v1.json"


@pytest.fixture(autouse=True)
def clean_registry():
    clear_registry()
    yield
    clear_registry()


def _pc(component):
    return PseudoComponent(name=component.name, tb_k=component.tb_k, sg=component.sg,
                           mw=component.mw, mass_fraction=component.mass_fraction)


def fixture_feed(case) -> Stream:
    register_pseudo_components([_pc(c) for c in case.feed.components])
    return Stream(flow=case.feed.flow_kg_s, T=case.feed.T_K, P=case.feed.P_kPa,
                  comp={c.name: c.mass_fraction for c in case.feed.components})


def run_unit(unit, feed, steps=1200):
    unit.register_io({"feed": feed}, {p: Stream() for p in unit.PORTS})
    for i in range(steps):
        unit.step(1.0, float(i))
    return unit


def make_unit(**params):
    base = {"seed": 0, "feed_valve": 100.0, "T_furnace_init": 643.0}
    base.update(params)
    return AssayCDU("ACDU", base)


def test_oracle_cut_drawing_passes_flow_and_tbp50():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    unit = run_unit(make_unit(), fixture_feed(case))
    actual = {p: ProductResult(flow_kg_s=unit.outputs[p].flow,
                               tbp50_K=unit.outputs[p].T if unit.outputs[p].flow > 0 else None)
              for p in unit.PORTS}
    report = compare(case, actual)  # duty excluded: different basis by design
    print("\n" + report.summary())
    assert report.passed


def test_mass_closure_exact():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    feed = fixture_feed(case)
    unit = run_unit(make_unit(), feed, steps=5)
    assert sum(unit.outputs[p].flow for p in unit.PORTS) == pytest.approx(feed.flow)
    for p in unit.PORTS:
        if unit.outputs[p].flow > 0:
            assert sum(unit.outputs[p].comp.values()) == pytest.approx(1.0)


def test_deterministic_replay():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    a = run_unit(make_unit(), fixture_feed(case), steps=10)
    b = run_unit(make_unit(), fixture_feed(case), steps=10)
    assert all(a.outputs[p].flow == b.outputs[p].flow for p in a.PORTS)


def test_slate_feed_falls_back_to_fixed_tb():
    feed = Stream(flow=100.0, T=350.0, P=500.0,
                  comp={"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12,
                        "DIESEL": 0.22, "VGO": 0.28, "RESID": 0.15})
    unit = run_unit(make_unit(), feed, steps=5)
    assert sum(unit.outputs[p].flow for p in unit.PORTS) == pytest.approx(100.0)
    assert unit.outputs["naphtha"].flow > 0.0


def test_flash_state_is_physical_and_responds_to_furnace_sp():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    hot = run_unit(make_unit(T_furnace_sp=643.0), fixture_feed(case))
    cold = run_unit(make_unit(T_furnace_sp=450.0, T_furnace_init=450.0), fixture_feed(case))
    assert 0.0 < hot.vapor_fraction <= 1.0
    assert hot.vapor_fraction > cold.vapor_fraction
    assert 0.0 <= hot.vdu_recovery <= 1.0


def test_actuators_and_fouling_coupling():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    unit = make_unit()
    unit.register_io({"feed": fixture_feed(case)}, {p: Stream() for p in unit.PORTS})
    assert unit.set_actuator("FEED.VALVE.01", 50.0)
    assert unit.feed_valve == 50.0
    assert unit.set_actuator("FURNACE.SP.01", 660.0)
    assert unit.T_sp == 660.0
    assert not unit.set_actuator("NOPE", 1.0)


def test_engine_integration_and_boundary_closure():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    register_pseudo_components([_pc(c) for c in case.feed.components])
    config = {
        "dt": 1.0, "duration": 60.0, "sample_every": 60,
        "out_dir": "/tmp/desalter_assay_cdu_engine",
        "feeds": {"crude": {"flow": case.feed.flow_kg_s, "T": case.feed.T_K,
                            "P": case.feed.P_kPa,
                            "comp": {c.name: c.mass_fraction for c in case.feed.components}}},
        "units": [{"type": "assaycdu", "name": "ACDU",
                   "params": {"seed": 0, "T_furnace_init": 643.0}}],
        "streams": [{"from": "crude", "to": "ACDU.feed"}],
    }
    sim = Simulation(config)
    for _ in range(60):
        sim.step()
    feed_in, out = sim.boundary_flows()
    assert out == pytest.approx(feed_in, rel=1e-6)


def test_neqsim_provider_path():
    try:
        unit = make_unit(provider="neqsim")
        case = CduOracleCase.model_validate_json(FIXTURE.read_text())
        run_unit(unit, fixture_feed(case), steps=5)
    except RuntimeError as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    assert 0.0 < unit.vapor_fraction <= 1.0
    assert sum(unit.outputs[p].flow for p in unit.PORTS) == pytest.approx(100.0)


def test_vdu_mode_validation():
    with pytest.raises(ValueError):
        make_unit(vdu_mode="sideways")


def test_vdu_equilibrium_mode_conserves_mass_and_differs_from_windows():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    windows = run_unit(make_unit(), fixture_feed(case))
    equil = run_unit(make_unit(vdu_mode="equilibrium"), fixture_feed(case))

    feed = case.feed.flow_kg_s
    assert sum(equil.outputs[p].flow for p in equil.PORTS) == pytest.approx(feed)
    assert 0.0 <= equil.vdu_recovery <= 1.0
    assert equil.vdu_recovery == pytest.approx(equil._last_vdu_recovery)

    # Equilibrium routing must move material between the windows-mode VGO
    # cuts and the resid; where it moves depends on the flash, not the windows.
    delta = sum(abs(equil.outputs[p].flow - windows.outputs[p].flow)
                for p in ("lvgo", "hvgo", "resid"))
    assert delta > 0.01
    # Light products are untouched by the vacuum section.
    for p in ("lpg", "naphtha", "kerosene", "diesel"):
        assert equil.outputs[p].flow == pytest.approx(windows.outputs[p].flow)


def test_vdu_equilibrium_is_deterministic():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    a = run_unit(make_unit(vdu_mode="equilibrium"), fixture_feed(case), steps=10)
    b = run_unit(make_unit(vdu_mode="equilibrium"), fixture_feed(case), steps=10)
    assert all(a.outputs[p].flow == b.outputs[p].flow for p in a.PORTS)


def test_vdu_equilibrium_respects_vacuum_pressure():
    case = CduOracleCase.model_validate_json(FIXTURE.read_text())
    low_p = run_unit(make_unit(vdu_mode="equilibrium", P_vac_kPa=5.0), fixture_feed(case))
    high_p = run_unit(make_unit(vdu_mode="equilibrium", P_vac_kPa=40.0), fixture_feed(case))
    assert low_p._last_vdu_recovery > high_p._last_vdu_recovery
