"""Unit-level energy balance: duties, closure identity, and residuals.

Closure is asserted against the identity documented in
``desalter.thermo.energy``:

    sum(implied duties) = H_boundary_out - H_feeds + mixing_defect + residual
"""
import pytest

from desalter.core.engine import Simulation
from desalter.scenarios.loader import load_scenario
from desalter.thermo import (IdealThermo, enthalpy_flow, flowsheet_energy,
                             unit_energy)
from desalter.core.stream import Stream

CLOSURE_TOL = 1e-3  # 0.1 % of boundary feed enthalpy

SPLITTER_CONFIG = {
    "dt": 1.0,
    "duration": 60.0,
    "sample_every": 60,
    "out_dir": "/tmp/desalter_energy_split",
    "feeds": {"crude": {"flow": 100.0, "T": 400.0, "P": 500.0,
                        "comp": {"NAPHTHA": 0.4, "DIESEL": 0.6}}},
    "units": [{"type": "flowsplitter", "name": "SPLIT",
               "params": {"splits": {"a": 0.4, "b": 0.6}, "seed": 7}}],
    "streams": [{"from": "crude", "to": "SPLIT.in"}],
}

CDU_FCC_CONFIG = {
    "dt": 1.0,
    "duration": 600.0,
    "sample_every": 300,
    "out_dir": "/tmp/desalter_energy_cdufcc",
    "feeds": {"crude": {"flow": 100.0, "T": 350.0, "P": 500.0,
                        "comp": {"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12,
                                 "DIESEL": 0.22, "VGO": 0.28, "RESID": 0.15}}},
    "units": [{"type": "cdu", "name": "CDU", "params": {"seed": 42}},
              {"type": "fcc", "name": "FCC", "params": {"seed": 43}}],
    "streams": [{"from": "crude", "to": "CDU.feed"},
                {"from": "CDU.hvgo", "to": "FCC.feed"}],
}


def run_settled(config) -> Simulation:
    sim = Simulation(config)
    n = int(round(sim.duration / sim.dt))
    for _ in range(n):
        sim.step()
    return sim


def closure_error(report) -> float:
    """Physical non-closure relative to total flowsheet duty."""
    return abs(report.non_closure) / max(abs(report.total_duty), 1e-9)


def test_enthalpy_flow_scales_with_flow():
    provider = IdealThermo()
    s = Stream(flow=10.0, T=500.0, P=300.0, comp={"DIESEL": 1.0})
    assert enthalpy_flow(s, provider) == pytest.approx(10.0 * provider.properties(s).h)
    assert enthalpy_flow(Stream(), provider) == 0.0


def test_adiabatic_splitter_has_zero_implied_duty():
    sim = run_settled(SPLITTER_CONFIG)
    ue = unit_energy(sim.units["SPLIT"], IdealThermo())
    assert ue.implied_duty == pytest.approx(0.0, abs=1e-9)
    assert ue.h_in == pytest.approx(ue.h_out)


def test_cdu_implied_furnace_duty_is_positive_and_plausible():
    sim = run_settled(CDU_FCC_CONFIG)
    duty = unit_energy(sim.units["CDU"], IdealThermo()).implied_duty
    # 100 kg/s crude heated from 350 K toward the 340-620 K cut outlets.
    assert duty > 0.0
    assert 5.0e3 < duty < 1.0e5  # kW; rough band for a 100 kg/s CDU


def test_cdu_fcc_closure_within_tolerance():
    """The 0.1% energy-closure gate: settled steady config, no dynamics."""
    report = flowsheet_energy(run_settled(CDU_FCC_CONFIG), IdealThermo())
    assert abs(report.residual) < 1e-6 * max(abs(report.total_duty), 1.0)
    assert closure_error(report) < CLOSURE_TOL


def test_full_normal_scenario_closure_within_documented_bound():
    """The full scenario runs continuous dynamics (coker cycle, catalyst
    decay), so stream lag is nonzero; the accounting identity stays exact and
    the physical non-closure stays within the documented 0.5% bound."""
    config = load_scenario("desalter/scenarios/normal_72h.yaml")
    config = config.model_copy(update={"duration_s": 1800.0,
                                       "out_dir": "/tmp/desalter_energy_full"})
    report = flowsheet_energy(run_settled(config), IdealThermo())
    assert abs(report.residual) < 1e-6 * max(abs(report.total_duty), 1.0)
    assert closure_error(report) < 5e-3
    assert report.feed_in > 0.0 and report.boundary_out > 0.0


def test_neqsim_closure_on_splitter_config():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        provider = NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    report = flowsheet_energy(run_settled(SPLITTER_CONFIG), provider)
    assert abs(report.residual) < 1e-6 * max(abs(report.total_duty), 1.0)
    assert closure_error(report) < CLOSURE_TOL
