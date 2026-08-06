"""Engine mass-closure test: minimal CDU -> FCC topology (SPEC §3.4, §8.2)."""
import pytest

from refinery_sim.core.engine import Simulation

CONFIG = {
    "dt": 1.0,
    "duration": 3600.0,      # 1 simulated hour
    "sample_every": 300,
    "out_dir": "/tmp/refinery_mb_run",
    "feeds": {
        "crude": {"flow": 100.0, "T": 350.0, "P": 500.0,
                  "comp": {"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12,
                           "DIESEL": 0.22, "VGO": 0.28, "RESID": 0.15}},
    },
    "units": [
        {"type": "cdu", "name": "CDU", "params": {"seed": 42}},
        {"type": "fcc", "name": "FCC", "params": {"seed": 43}},
    ],
    "streams": [
        {"from": "crude", "to": "CDU.feed"},
        {"from": "CDU.hvgo", "to": "FCC.feed"},
    ],
}


def test_topology_order():
    sim = Simulation(CONFIG)
    assert sim.order.index("CDU") < sim.order.index("FCC")
    assert set(sim.units) == {"CDU", "FCC"}


def test_mass_closure_one_hour():
    sim = Simulation(CONFIG)
    # warm up 10 min so transient furnace/riser dynamics settle
    for _ in range(600):
        sim.step()
    feed0, _ = sim.boundary_flows()
    assert feed0 == pytest.approx(100.0)

    # integrate boundary in/out over a full simulated hour
    in_acc = 0.0
    out_acc = 0.0
    n = 3600
    for _ in range(n):
        sim.step()
        fin, fout = sim.boundary_flows()
        in_acc += fin * sim.dt
        out_acc += fout * sim.dt
    closure = abs(in_acc - out_acc) / in_acc
    assert closure < 0.01, f"mass closure {closure:.4%} exceeds 1%"


def test_run_returns_result_and_files():
    sim = Simulation(dict(CONFIG, duration=600.0, out_dir="/tmp/refinery_mb_run2"))
    res = sim.run()
    assert res.history is not None and not res.history.empty
    assert {"time_s", "tag", "value", "unit_id", "kind"} <= set(res.history.columns)
    assert "sensors" in res.files and "meta" in res.files
    assert res.compositions is not None and not res.compositions.empty
    assert {"time_s", "stream_id", "component", "mass_frac"} <= set(res.compositions.columns)
