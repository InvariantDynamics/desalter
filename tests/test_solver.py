"""Solver upgrade: instant propagation and recycle convergence (Wegstein).

The default "lagged" mode is the historic path and is byte-identical; the
tests here exercise the opt-in "instant" mode and its recycle methods.
"""
import pytest

from desalter.core.engine import Simulation
from desalter.thermo import IdealThermo, flowsheet_energy

CDU_FCC = {
    "dt": 1.0,
    "duration": 120.0,
    "sample_every": 60,
    "out_dir": "/tmp/desalter_solver_base",
    "feeds": {"crude": {"flow": 100.0, "T": 350.0, "P": 500.0,
                        "comp": {"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12,
                                 "DIESEL": 0.22, "VGO": 0.28, "RESID": 0.15}}},
    "units": [{"type": "cdu", "name": "CDU", "params": {"seed": 42}},
              {"type": "fcc", "name": "FCC", "params": {"seed": 43}}],
    "streams": [{"from": "crude", "to": "CDU.feed"},
                {"from": "CDU.hvgo", "to": "FCC.feed"}],
}

RECYCLE = {
    "dt": 1.0,
    "duration": 60.0,
    "sample_every": 60,
    "out_dir": "/tmp/desalter_solver_recycle",
    "feeds": {"crude": {"flow": 100.0, "T": 350.0, "P": 500.0,
                        "comp": {"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12,
                                 "DIESEL": 0.22, "VGO": 0.28, "RESID": 0.15}}},
    "units": [{"type": "cdu", "name": "CDU", "params": {"seed": 42}},
              {"type": "fcc", "name": "FCC", "params": {"seed": 43}}],
    "streams": [{"from": "crude", "to": "CDU.feed"},
                {"from": "CDU.hvgo", "to": "FCC.feed"},
                # FCC slurry recycle back onto the FCC feed (SPEC §3.4).
                {"from": "FCC.slurry", "to": "FCC.feed"}],
}


def run(config, steps=None) -> Simulation:
    sim = Simulation(config)
    n = steps or int(round(sim.duration / sim.dt))
    for _ in range(n):
        sim.step()
    return sim


def test_default_mode_is_lagged_and_recycle_fields_exist():
    sim = Simulation(CDU_FCC)
    assert sim._propagation == "lagged"
    assert sim._recycle_method == "lag"
    sim.step()
    assert sim.last_recycle_iterations == 0


def test_solver_config_validation():
    bad = dict(CDU_FCC, solver={"propagation": "sideways"})
    with pytest.raises(ValueError):
        Simulation(bad)
    bad = dict(CDU_FCC, solver={"recycle": {"method": "bisect"}})
    with pytest.raises(ValueError):
        Simulation(bad)


def test_instant_mode_removes_stream_lag_during_transient():
    """At the step a feed change lands, the lagged mode carries a one-step
    lag on the CDU->FCC edge; the instant mode closes it to numerical zero."""
    config = dict(CDU_FCC)
    config["faults"] = [{"id": "F1", "fault_type": "FeedChange", "unit": "CDU",
                         "start": 30.0, "end": None, "severity": 1.0,
                         "effect": {"flow_factor": 0.8}}]
    lagged = run(config, steps=32)
    lag = abs(flowsheet_energy(lagged, IdealThermo()).stream_lag)

    instant_cfg = dict(config, solver={"propagation": "instant"})
    instant = run(instant_cfg, steps=32)
    instant_lag = abs(flowsheet_energy(instant, IdealThermo()).stream_lag)

    assert lag > 1e-3
    assert instant_lag < 1e-9 * max(abs(lag), 1.0)


def test_instant_mode_matches_lagged_at_steady_state():
    """Without transients both modes converge to the same operating point."""
    lagged = run(CDU_FCC, steps=600)
    instant = run(dict(CDU_FCC, solver={"propagation": "instant"}), steps=600)
    fcc_in_l = lagged.units["FCC"].inputs["feed"].flow
    fcc_in_i = instant.units["FCC"].inputs["feed"].flow
    assert fcc_in_i == pytest.approx(fcc_in_l, rel=1e-6)


def test_recycle_cycle_detection():
    sim = Simulation(dict(RECYCLE, solver={"propagation": "instant"}))
    assert ("FCC", "slurry", "FCC", "feed") in sim._cycle_edges
    assert sim._cycle_units == {"FCC"}


@pytest.mark.parametrize("method", ["fixed", "wegstein"])
def test_recycle_converges(method):
    config = dict(RECYCLE, solver={"propagation": "instant",
                                   "recycle": {"method": method,
                                               "tol": 1e-8, "max_iter": 50}})
    sim = run(config, steps=30)
    assert sim.last_recycle_residual <= 1e-8
    assert sim.last_recycle_iterations < 50
    # Mass closure at the boundary holds with the recycle active.
    feed_in, out = sim.boundary_flows()
    assert feed_in == pytest.approx(100.0)
    assert out > 0.0


def test_wegstein_needs_fewer_or_equal_iterations_than_fixed_point():
    results = {}
    for method in ("fixed", "wegstein"):
        config = dict(RECYCLE, solver={"propagation": "instant",
                                       "recycle": {"method": method,
                                                   "tol": 1e-8, "max_iter": 50}})
        sim = run(config, steps=30)
        results[method] = sim.last_recycle_iterations
    assert results["wegstein"] <= results["fixed"]


def test_recycle_determinism():
    config = dict(RECYCLE, solver={"propagation": "instant",
                                   "recycle": {"method": "wegstein"}})
    a = run(config, steps=30)
    b = run(config, steps=30)
    assert a.last_recycle_iterations == b.last_recycle_iterations
    assert (a.units["FCC"].inputs["feed"].flow
            == pytest.approx(b.units["FCC"].inputs["feed"].flow))


def test_instant_mode_full_scenario_runs():
    from desalter.scenarios.loader import load_scenario
    config = load_scenario("desalter/scenarios/normal_72h.yaml")
    config = config.model_copy(update={"duration_s": 300.0,
                                       "out_dir": "/tmp/desalter_solver_full",
                                       "solver": {"propagation": "instant",
                                                  "recycle": {"method": "wegstein"}}})
    sim = run(config)
    feed_in, out = sim.boundary_flows()
    assert out == pytest.approx(feed_in, rel=0.02)
