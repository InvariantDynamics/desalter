"""Unit-level tests: mass conservation per unit, plausibility bands (SPEC §8.5)."""
import math

import pytest

from refinery_sim.core.stream import Stream
from refinery_sim.units import (AromaticsComplex, CrudeUnit, DelayedCoker,
                                FluidCatCracker, Hydrocracker, Hydrotreater,
                                NaphthaReformer, Polymerizer, SteamCracker,
                                SulfurUnit)

CRUDE = Stream(flow=100.0, T=350.0, P=500.0,
               comp={"LPG": 0.03, "NAPHTHA": 0.20, "KEROSENE": 0.12, "DIESEL": 0.22,
                     "VGO": 0.28, "RESID": 0.15})


def run_unit(unit, inputs, steps=2000, dt=1.0):
    unit.register_io(inputs, {p: Stream() for p in getattr(unit, "PORTS", [])})
    for i in range(steps):
        unit.step(dt, float(i))
    return unit


def out_mass(unit):
    return sum(s.flow for s in unit.outputs.values())


def test_stream_mix():
    a = Stream(flow=2.0, T=300.0, P=200.0, comp={"NAPHTHA": 1.0})
    b = Stream(flow=2.0, T=400.0, P=300.0, comp={"DIESEL": 1.0})
    m = a.mix(b)
    assert m.flow == pytest.approx(4.0)
    assert m.T == pytest.approx(350.0)
    assert m.P == pytest.approx(200.0)
    assert m.comp["NAPHTHA"] == pytest.approx(0.5)
    assert sum(m.comp.values()) == pytest.approx(1.0)


def test_cdu_conservation_and_cuts():
    u = run_unit(CrudeUnit("CDU", {"seed": 1}), {"feed": CRUDE})
    assert out_mass(u) == pytest.approx(CRUDE.flow, rel=1e-9)
    assert u.outputs["naphtha"].flow == pytest.approx(20.0, rel=1e-6)
    assert u.outputs["resid"].flow > 0
    assert 570 < u.T_furnace <= 631  # furnace heated toward setpoint


def test_fcc_gasoline_yield_band():
    # SPEC §8.5: FCC gasoline 40-55 wt% of feed
    feed = Stream(flow=50.0, T=520.0, P=300.0, comp={"VGO": 1.0})
    u = run_unit(FluidCatCracker("FCC", {"seed": 2}), {"feed": feed})
    assert out_mass(u) == pytest.approx(feed.flow, rel=1e-9)
    gasoline_wt = u.outputs["gasoline"].flow / feed.flow
    assert 0.40 <= gasoline_wt <= 0.55
    assert 0.2 <= u.activity <= 1.0
    # catalyst decay fault accelerates activity loss
    class Fault:
        id = "f1"; fault_type = "CatalystDecay"; severity = 1.0
    u2 = FluidCatCracker("FCC2", {"seed": 3})
    u2.register_io({"feed": feed}, {})
    u2.apply_fault(Fault())
    a0 = u2.activity
    for i in range(5000):
        u2.step(1.0, float(i))
    u3 = run_unit(FluidCatCracker("FCC3", {"seed": 3}), {"feed": feed}, steps=5000)
    assert u2.activity < u3.activity


def test_hydrocracker():
    feed = Stream(flow=40.0, T=600.0, P=9000.0, comp={"VGO": 1.0})
    h2 = Stream(flow=1.2, T=400.0, P=9000.0, comp={"H2": 1.0})
    u = run_unit(Hydrocracker("HC", {"seed": 4}), {"feed": feed, "h2": h2})
    in_mass = feed.flow + h2.flow
    assert out_mass(u) == pytest.approx(in_mass, rel=1e-9)
    assert 0.3 < u.conv < 0.95
    assert u.outputs["diesel"].flow > u.outputs["naphtha"].flow
    assert u.h2_used > 0


def test_coker_conservation():
    feed = Stream(flow=15.0, T=700.0, P=400.0, comp={"RESID": 1.0})
    u = run_unit(DelayedCoker("COKER", {"seed": 5}), {"feed": feed}, steps=500)
    assert out_mass(u) == pytest.approx(feed.flow, rel=1e-9)
    assert u.outputs["coke"].flow == pytest.approx(feed.flow * 0.25, rel=0.15)


def test_hydrotreater():
    feed = Stream(flow=30.0, T=560.0, P=4000.0, comp={"DIESEL": 1.0})
    h2 = Stream(flow=0.3, T=400.0, P=4000.0, comp={"H2": 1.0})
    u = run_unit(Hydrotreater("HT", {"seed": 6, "sulfur_wt": 0.02}),
                 {"feed": feed, "h2": h2})
    assert out_mass(u) == pytest.approx(feed.flow + h2.flow, rel=1e-9)
    assert u.h2s_prod > 0
    assert u.outputs["offgas"].comp.get("H2S", 0) > 0.5


def test_reformer_h2_band():
    # SPEC §8.5: reformer H2 2-4 wt% of feed
    feed = Stream(flow=25.0, T=700.0, P=600.0, comp={"NAPHTHA": 1.0})
    u = run_unit(NaphthaReformer("REF", {"seed": 7}), {"feed": feed})
    assert out_mass(u) == pytest.approx(feed.flow, rel=1e-9)
    h2_wt = u.outputs["h2"].flow / feed.flow
    assert 0.02 <= h2_wt <= 0.04
    assert u.outputs["reformate"].comp["BTX"] > 0.4


def test_sulfur_recovery():
    feed = Stream(flow=2.0, T=330.0, P=200.0, comp={"H2S": 0.5, "FUEL_GAS": 0.5})
    u = run_unit(SulfurUnit("SRU", {"seed": 8}), {"feed": feed}, steps=10)
    rec = u.claus_recovery * u.tgtu_recovery
    expected = feed.component_flow("H2S") * rec * (32.06 / 34.08)
    assert u.outputs["sulfur"].flow == pytest.approx(expected, rel=1e-6)
    assert out_mass(u) == pytest.approx(feed.flow - feed.component_flow("H2S") * rec
                                        * (1 - 32.06 / 34.08), rel=1e-6)


def test_steam_cracker_ethylene_band():
    # SPEC §8.5: ethylene 25-35 wt% of naphtha feed at design severity
    feed = Stream(flow=20.0, T=850.0, P=300.0, comp={"NAPHTHA": 1.0})
    steam = Stream(flow=10.0, T=520.0, P=300.0, comp={"FUEL_GAS": 1.0})
    u = run_unit(SteamCracker("SC", {"seed": 9}), {"feed": feed, "steam": steam}, steps=3000)
    c2_wt = u.outputs["ethylene"].flow / feed.flow
    assert 0.25 <= c2_wt <= 0.35
    assert out_mass(u) == pytest.approx(feed.flow + steam.flow, rel=1e-9)
    # fouling reduces coil temperature
    class Fault:
        id = "f2"; fault_type = "Fouling"; severity = 1.0
    u.apply_fault(Fault())
    T_before = u.T_coil
    for i in range(2000):
        u.step(1.0, float(i))
    assert u.T_coil < T_before - 20.0


def test_aromatics_split():
    feed = Stream(flow=10.0, T=320.0, P=200.0, comp={"BTX": 0.6, "NAPHTHA": 0.4})
    u = run_unit(AromaticsComplex("ARO", {"seed": 10}), {"feed": feed}, steps=5)
    btx = feed.component_flow("BTX")
    for port, w in {"benzene": 0.25, "toluene": 0.45, "xylene": 0.30}.items():
        assert u.outputs[port].flow == pytest.approx(btx * w, rel=0.1)
    assert u.outputs["raffinate"].flow == pytest.approx(4.0, rel=1e-6)


def test_polymerizer():
    feed = Stream(flow=8.0, T=350.0, P=2500.0, comp={"ETHYLENE": 1.0})
    u = run_unit(Polymerizer("PE1", {"seed": 11, "product": "PE"}), {"feed": feed},
                 steps=5000)
    assert out_mass(u) == pytest.approx(feed.flow, rel=1e-9)
    assert u.conv > 0.7
    assert u.outputs["polymer"].flow == pytest.approx(feed.flow * u.conv, rel=1e-6)


def test_sensors_noisy_and_faults():
    feed = Stream(flow=50.0, T=520.0, P=300.0, comp={"VGO": 1.0})
    u = run_unit(FluidCatCracker("FCC", {"seed": 12}), {"feed": feed}, steps=5)
    s = u.sensors()
    assert "REACTOR.T.01" in s and abs(s["REACTOR.T.01"] - u.T_riser) < 5.0

    class Drift:
        id = "d1"; fault_type = "SensorDrift"; severity = 1.0

        def sensor_offset(self, tag, t):
            return 10.0 if "REACTOR.T" in tag else 0.0
    u.apply_fault(Drift())
    s2 = u.sensors()
    assert s2["REACTOR.T.01"] - s["REACTOR.T.01"] == pytest.approx(10.0, abs=3.0)
    u.clear_fault("d1")
    assert not u.active_faults
