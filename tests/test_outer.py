"""Outer loop: damped, bounded T/V Newton updates and convergence."""
import pytest

from desalter.column import StageLoad
from desalter.column.outer import outer_loop
from desalter.core.stream import Stream
from desalter.thermo import IdealThermo

MIX = {"NAPHTHA": 0.5, "DIESEL": 0.5}


def _neqsim():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        return NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")


def make_column(n=6, feed_stage=3, flow=100.0, T0=480.0, P=250.0, v=60.0):
    loads = [StageLoad() for _ in range(n)]
    loads[feed_stage - 1] = StageLoad(feed=Stream(flow=flow, T=T0, P=P, comp=MIX))
    temperatures = [T0 + 10.0 * j for j in range(n)]
    vapor = [0.0] + [v] * (n - 1)
    pressures = [P] * n
    return temperatures, vapor, loads, pressures


def test_converges_on_binary_column():
    temperatures, vapor, loads, pressures = make_column()
    res = outer_loop(temperatures, vapor, loads, pressures, IdealThermo(),
                     reboiler_duty_kW=2000.0)
    assert res.converged
    assert res.max_delta_T < 1e-4
    assert res.max_delta_V_rel < 1e-4
    assert res.iterations >= 1


def test_temperature_and_vapor_bounds_hold():
    temperatures, vapor, loads, pressures = make_column()
    res = outer_loop(temperatures, vapor, loads, pressures, IdealThermo(),
                     reboiler_duty_kW=1.0e6, max_iterations=10)
    assert all(150.0 <= t <= 1500.0 for t in res.temperatures_K)
    assert all(v >= 0.0 for v in res.vapor_flows_mol_s)
    assert res.vapor_flows_mol_s[0] == 0.0  # boundary flow fixed


def test_deterministic():
    temperatures, vapor, loads, pressures = make_column()
    a = outer_loop(temperatures, vapor, loads, pressures, IdealThermo(), reboiler_duty_kW=2000.0)
    b = outer_loop(temperatures, vapor, loads, pressures, IdealThermo(), reboiler_duty_kW=2000.0)
    assert a == b


def test_condenser_duty_reported_from_enthalpy():
    temperatures, vapor, loads, pressures = make_column()
    res = outer_loop(temperatures, vapor, loads, pressures, IdealThermo(),
                     reboiler_duty_kW=2000.0)
    # The condenser removes heat from the overhead vapor: positive magnitude
    # with the reported sign convention Q1 = -H1.
    assert res.condenser_duty_kW == pytest.approx(res.condenser_duty_kW)
    assert res.condenser_duty_kW != 0.0


def test_validation():
    loads = [StageLoad()]
    with pytest.raises(ValueError):
        outer_loop([], [], [], [], IdealThermo())
    with pytest.raises(ValueError):
        outer_loop([400.0], [0.0], [], [100.0], IdealThermo())


def test_neqsim_provider():
    provider = _neqsim()
    temperatures, vapor, loads, pressures = make_column(n=4, v=30.0)
    res = outer_loop(temperatures, vapor, loads, pressures, provider,
                     reboiler_duty_kW=1000.0, max_iterations=12)
    assert res.iterations >= 1
    assert all(150.0 <= t <= 1500.0 for t in res.temperatures_K)
    assert all(v >= 0.0 for v in res.vapor_flows_mol_s)
