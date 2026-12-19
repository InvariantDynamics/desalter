"""Provider enthalpy: reference states, analytic checks, energy-balance basis."""
import pytest

from desalter.core.stream import Stream
from desalter.thermo import IdealThermo, ThermoProperties

T_REF = 298.15


def test_ideal_enthalpy_is_zero_at_reference_temperature():
    s = Stream(flow=1.0, T=T_REF, P=200.0, comp={"NAPHTHA": 0.5, "DIESEL": 0.5})
    assert IdealThermo().properties(s).h == pytest.approx(0.0)


def test_ideal_enthalpy_matches_analytic_cp_integral():
    # NAPHTHA: cp_a = 2.0, cp_b = 0.0008 -> h = 2.0*100 + 0.0008*100^2/2 = 204 kJ/kg
    s = Stream(flow=1.0, T=T_REF + 100.0, P=200.0, comp={"NAPHTHA": 1.0})
    assert IdealThermo().properties(s).h == pytest.approx(204.0)


def test_ideal_enthalpy_is_mass_weighted_and_monotonic():
    thermo = IdealThermo()
    cold = Stream(flow=1.0, T=400.0, P=200.0, comp={"NAPHTHA": 0.5, "DIESEL": 0.5})
    hot = cold.copy(T=600.0)
    h_cold, h_hot = thermo.properties(cold).h, thermo.properties(hot).h
    assert h_hot > h_cold
    pure_n = thermo.properties(cold.copy(comp={"NAPHTHA": 1.0})).h
    pure_d = thermo.properties(cold.copy(comp={"DIESEL": 1.0})).h
    assert h_cold == pytest.approx(0.5 * (pure_n + pure_d))


def test_furnace_duty_from_enthalpy_difference():
    # Heat 100 kg/s of diesel from 400 K to 600 K: duty = flow * (h2 - h1).
    thermo = IdealThermo()
    s_in = Stream(flow=100.0, T=400.0, P=500.0, comp={"DIESEL": 1.0})
    s_out = s_in.copy(T=600.0)
    duty_kw = s_in.flow * (thermo.properties(s_out).h - thermo.properties(s_in).h)
    # Diesel cp(T) = 2.1 + 0.0007*(T - 298.15); integrating from 400 to 600:
    # dH = 2.1*200 + 0.0007/2 * (301.85^2 - 101.85^2) = 448.259 kJ/kg
    assert duty_kw == pytest.approx(100.0 * 448.259)


def test_neqsim_enthalpy_is_finite_and_monotonic_in_liquid():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        provider = NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    cold = Stream(flow=10.0, T=300.0, P=5000.0, comp={"VGO": 1.0})
    hot = cold.copy(T=500.0)
    h_cold = provider.properties(cold).h
    h_hot = provider.properties(hot).h
    assert isinstance(h_cold, float)
    assert h_hot > h_cold
    # Sensible-heat magnitude check: 200 K at roughly 2 kJ/kgK.
    assert 200.0 < (h_hot - h_cold) < 800.0


def test_thermo_properties_requires_enthalpy():
    with pytest.raises(TypeError):
        ThermoProperties(mw=100.0, cp=2.0, density=800.0)  # missing h
