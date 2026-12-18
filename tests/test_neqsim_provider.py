"""NeqSim-backed provider: invariants for the optional rigorous backend.

These tests skip unless the ``neqsim`` extra is installed and a Java 17+
runtime is reachable (set JAVA_HOME).
"""
import pytest

from desalter.core.stream import Stream
from desalter.thermo import IdealThermo, ThermoProvider


def _provider():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        return NeqSimThermo()
    except Exception as exc:  # missing extra, missing JVM, or JVM startup failure
        pytest.skip(f"NeqSim unavailable: {exc}")


@pytest.fixture(scope="module")
def provider():
    return _provider()


def test_implements_provider_protocol(provider):
    assert isinstance(provider, ThermoProvider)
    assert provider.name == "neqsim"


def test_properties_are_physical(provider):
    s = Stream(flow=10.0, T=450.0, P=500.0, comp={"NAPHTHA": 0.5, "DIESEL": 0.5})
    p = provider.properties(s)
    assert p.mw > 50.0
    assert p.cp > 0.0
    assert p.density > 0.0


def test_flash_light_ends_are_all_vapor(provider):
    s = Stream(flow=10.0, T=400.0, P=50.0, comp={"H2": 0.5, "FUEL_GAS": 0.5})
    ph = provider.flash(s)
    assert ph.vapor_fraction == 1.0
    assert not ph.two_phase
    assert ph.vapor.flow == pytest.approx(s.flow)


def test_flash_heavy_ends_are_all_liquid(provider):
    s = Stream(flow=10.0, T=400.0, P=5000.0, comp={"RESID": 0.7, "VGO": 0.3})
    ph = provider.flash(s)
    assert ph.vapor_fraction == 0.0
    assert not ph.two_phase
    assert ph.liquid.flow == pytest.approx(s.flow)


def test_flash_two_phase_conserves_mass(provider):
    s = Stream(flow=100.0, T=550.0, P=300.0,
               comp={"NAPHTHA": 0.25, "KEROSENE": 0.25, "DIESEL": 0.25, "VGO": 0.25})
    ph = provider.flash(s)
    assert ph.two_phase
    assert ph.vapor.flow + ph.liquid.flow == pytest.approx(s.flow)
    for c in s.comp:
        assert s.component_flow(c) == pytest.approx(
            ph.vapor.component_flow(c) + ph.liquid.component_flow(c), abs=1e-6)
    assert sum(ph.vapor.comp.values()) == pytest.approx(1.0)
    assert sum(ph.liquid.comp.values()) == pytest.approx(1.0)


def test_flash_is_deterministic(provider):
    s = Stream(flow=50.0, T=520.0, P=250.0,
               comp={"NAPHTHA": 0.4, "KEROSENE": 0.3, "DIESEL": 0.3})
    a, b = provider.flash(s), provider.flash(s)
    assert a.vapor_fraction == b.vapor_fraction
    assert a.vapor.comp == pytest.approx(b.vapor.comp)
    assert a.liquid.comp == pytest.approx(b.liquid.comp)


def test_k_values_cover_the_feed_and_order_by_volatility(provider):
    s = Stream(flow=1.0, T=500.0, P=300.0,
               comp={"H2": 0.05, "NAPHTHA": 0.45, "DIESEL": 0.30, "RESID": 0.20})
    k = provider.k_values(s)
    assert set(k) == set(s.comp)
    assert k["H2"] > k["NAPHTHA"] > k["DIESEL"] > k["RESID"]


def test_ideal_and_neqsim_agree_on_direction():
    s = Stream(flow=100.0, T=550.0, P=300.0,
               comp={"NAPHTHA": 0.25, "KEROSENE": 0.25, "DIESEL": 0.25, "VGO": 0.25})
    ideal = IdealThermo().flash(s)
    rigorous = _provider().flash(s)
    assert ideal.two_phase and rigorous.two_phase
    # Both are screening models; they must agree on the direction, not the digits.
    assert abs(ideal.vapor_fraction - rigorous.vapor_fraction) < 0.35
    assert ideal.vapor.comp["NAPHTHA"] > ideal.liquid.comp["NAPHTHA"]
    assert rigorous.vapor.comp["NAPHTHA"] > rigorous.liquid.comp["NAPHTHA"]
