"""ThermoProvider seam: ideal Raoult's law contract and invariants."""
import pytest

from refinery_sim.core.components import COMPONENTS
from refinery_sim.core.stream import Stream
from refinery_sim.thermo import IdealThermo, PhaseState, ThermoProvider


def test_ideal_implements_provider_protocol():
    assert isinstance(IdealThermo(), ThermoProvider)
    assert IdealThermo.name == "ideal"


def test_properties_match_stream_props():
    s = Stream(flow=10.0, T=400.0, P=200.0, comp={"NAPHTHA": 0.5, "DIESEL": 0.5})
    p = IdealThermo().properties(s)
    assert p.mw == pytest.approx(s.props["mw"])
    assert p.cp == pytest.approx(s.props["cp"])
    # Ideal gas: rho = P * MW / (R * T), P in kPa, R in kJ/(kmol K).
    assert p.density == pytest.approx(200.0 * p.mw / (8.314462618 * 400.0))


@pytest.mark.parametrize("component", ["NAPHTHA", "KEROSENE", "DIESEL", "VGO", "RESID"])
def test_vapor_pressure_is_anchored_at_normal_boiling_point(component):
    tb = COMPONENTS[component]["tb"]
    assert IdealThermo().vapor_pressure(component, tb) == pytest.approx(101.325)


def test_vapor_pressure_increases_with_temperature():
    thermo = IdealThermo()
    assert thermo.vapor_pressure("NAPHTHA", 500.0) > thermo.vapor_pressure("NAPHTHA", 400.0)


def test_vapor_pressure_rejects_nonpositive_temperature():
    with pytest.raises(ValueError):
        IdealThermo().vapor_pressure("NAPHTHA", 0.0)


def test_k_values_ordered_by_volatility():
    s = Stream(flow=1.0, T=600.0, P=300.0,
               comp={"H2": 0.1, "NAPHTHA": 0.3, "DIESEL": 0.3, "RESID": 0.3})
    k = IdealThermo().k_values(s)
    assert k["H2"] > k["NAPHTHA"] > k["DIESEL"] > k["RESID"]


def test_flash_light_ends_are_all_vapor():
    s = Stream(flow=10.0, T=400.0, P=50.0, comp={"H2": 0.5, "FUEL_GAS": 0.5})
    ph = IdealThermo().flash(s)
    assert ph.vapor_fraction == 1.0
    assert not ph.two_phase
    assert ph.vapor.flow == pytest.approx(s.flow)
    assert ph.liquid.flow == pytest.approx(0.0)


def test_flash_heavy_ends_are_all_liquid():
    s = Stream(flow=10.0, T=400.0, P=5000.0, comp={"RESID": 0.7, "VGO": 0.3})
    ph = IdealThermo().flash(s)
    assert ph.vapor_fraction == 0.0
    assert not ph.two_phase
    assert ph.liquid.flow == pytest.approx(s.flow)
    assert ph.vapor.flow == pytest.approx(0.0)


def test_flash_two_phase_conserves_mass():
    s = Stream(flow=100.0, T=550.0, P=300.0,
               comp={"NAPHTHA": 0.25, "KEROSENE": 0.25, "DIESEL": 0.25, "VGO": 0.25})
    ph = IdealThermo().flash(s)
    assert ph.two_phase
    assert ph.vapor.flow + ph.liquid.flow == pytest.approx(s.flow)
    for c in s.comp:
        assert s.component_flow(c) == pytest.approx(
            ph.vapor.component_flow(c) + ph.liquid.component_flow(c), abs=1e-9)
    assert sum(ph.vapor.comp.values()) == pytest.approx(1.0)
    assert sum(ph.liquid.comp.values()) == pytest.approx(1.0)


def test_flash_is_deterministic_and_does_not_mutate_input():
    s = Stream(flow=50.0, T=520.0, P=250.0,
               comp={"NAPHTHA": 0.4, "KEROSENE": 0.3, "DIESEL": 0.3})
    before = dict(s.comp)
    a = IdealThermo().flash(s)
    b = IdealThermo().flash(s)
    assert isinstance(a, PhaseState)
    assert a == b
    assert s.comp == before


def test_flash_zero_flow():
    s = Stream(flow=0.0, T=300.0, P=100.0, comp={"NAPHTHA": 1.0})
    ph = IdealThermo().flash(s)
    assert ph.vapor.flow == 0.0 and ph.liquid.flow == 0.0
    assert ph.vapor_fraction == 0.0
