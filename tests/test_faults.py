"""Tests for control (PID, Valve) and faults (library, scheduler)."""
from __future__ import annotations

import pytest

from refinery_sim.control.pid import PID
from refinery_sim.control.valve import Valve
from refinery_sim.faults.library import (
    FAULT_TYPES, CatalystDecay, FeedChange, Fault, Fouling, PumpTrip,
    SensorBias, SensorDrift, UtilityLoss, ValveStiction,
)
from refinery_sim.faults.scheduler import Scheduler


# ----------------------------------------------------------------- PID
class TestPID:
    def test_contract_signature(self):
        pid = PID(setpoint=100.0, kp=1.0, ki=0.1, kd=0.01,
                  output_limits=(0.0, 100.0))
        out = pid.update(measured=90.0, dt=1.0)
        assert 0.0 <= out <= 100.0

    def test_output_limits_respected(self):
        pid = PID(setpoint=1e6, kp=10.0, output_limits=(0.0, 100.0))
        for _ in range(100):
            out = pid.update(0.0, 1.0)
        assert out == 100.0

    def test_converges_for_first_order_plant(self):
        pid = PID(setpoint=50.0, kp=0.5, ki=0.2, output_limits=(0.0, 100.0))
        x = 0.0
        for _ in range(3000):
            u = pid.update(x, 0.1)
            x += 0.1 * (u - x)  # first-order plant toward input u
        assert abs(x - 50.0) < 1.0

    def test_anti_windup_integral_stays_bounded(self):
        pid = PID(setpoint=1e9, kp=1.0, ki=10.0, output_limits=(0.0, 10.0))
        for _ in range(1000):
            pid.update(0.0, 1.0)
        assert abs(pid._integral) < 1e3  # not wound up to ~1e12
        # Recovers quickly once the setpoint becomes reachable.
        pid.setpoint = 5.0
        outs = [pid.update(0.0, 1.0) for _ in range(5)]
        assert outs[-1] < 50.0

    def test_invalid_dt(self):
        pid = PID(setpoint=1.0)
        with pytest.raises(ValueError):
            pid.update(0.0, 0.0)


# ----------------------------------------------------------------- Valve
class TestValve:
    def test_first_order_tracking(self):
        v = Valve(tau=5.0, position=0.0)
        for _ in range(500):
            pos = v.update(100.0, 1.0)
        assert pos == pytest.approx(100.0, abs=0.5)

    def test_time_constant(self):
        v = Valve(tau=10.0, position=0.0)
        pos = v.update(100.0, 10.0)  # one tau -> ~63.2%
        assert pos == pytest.approx(63.2, abs=0.5)

    def test_stiction_blocks_small_moves(self):
        v = Valve(tau=1.0, stiction=2.0, position=50.0)
        assert v.update(51.0, 1.0) == 50.0       # inside deadband: stuck
        assert v.update(55.0, 1.0) > 50.0        # outside deadband: moves

    def test_travel_clipped(self):
        v = Valve(tau=1.0, position=95.0)
        for _ in range(100):
            pos = v.update(150.0, 1.0)
        assert pos == 100.0

    def test_opening_fraction(self):
        assert Valve(position=50.0).opening() == 0.5


# ----------------------------------------------------------------- Faults
class TestFaultLibrary:
    def test_all_eight_types_registered(self):
        assert set(FAULT_TYPES) == {
            "Fouling", "PumpTrip", "ValveStiction", "SensorDrift",
            "SensorBias", "FeedChange", "CatalystDecay", "UtilityLoss",
        }

    def test_base_contract_fields(self):
        f = Fouling(id="a", unit="FCC", start=10.0, end=20.0, severity=0.5)
        assert isinstance(f, Fault)
        assert f.fault_type == "Fouling"
        assert f.severity == 0.5
        assert isinstance(f.labels, dict)
        assert f.labels["fault_type"] == "Fouling"

    def test_is_active_window(self):
        f = PumpTrip(id="a", unit="CDU", start=10.0, end=20.0)
        assert not f.is_active(9.9)
        assert f.is_active(10.0)
        assert not f.is_active(20.0)
        open_ended = PumpTrip(id="b", unit="CDU", start=10.0, end=None)
        assert open_ended.is_active(1e9)

    def test_severity_validation(self):
        with pytest.raises(ValueError):
            Fouling(id="a", unit="FCC", start=0.0, severity=1.5)

    def test_end_before_start_rejected(self):
        with pytest.raises(ValueError):
            PumpTrip(id="a", unit="CDU", start=20.0, end=10.0)

    def test_sensor_drift_ramps(self):
        d = SensorDrift(id="d", unit="CDU", start=100.0, severity=0.5,
                        labels={"rate_per_hour": 0.02})
        assert d.drift_fraction(50.0) == 0.0
        assert d.drift_fraction(3700.0) == pytest.approx(0.01)

    def test_sensor_bias_scales_with_severity(self):
        b = SensorBias(id="b", unit="CDU", start=0.0, severity=0.5,
                       labels={"bias_fraction": 0.10})
        assert b.bias() == pytest.approx(0.05)

    def test_effects_are_machine_readable(self):
        assert Fouling(id="f", unit="SC", start=0, severity=1.0
                       ).effect["ua_multiplier"] == pytest.approx(0.6)
        assert PumpTrip(id="p", unit="CDU", start=0, severity=1.0
                        ).effect["flow_multiplier"] == 0.0
        assert ValveStiction(id="v", unit="FCC", start=0, severity=0.5
                             ).effect["stiction_pct"] == 5.0
        assert FeedChange(id="fc", unit="CDU", start=0, severity=0.5
                          ).effect["flow_factor"] == 0.85
        assert CatalystDecay(id="cd", unit="FCC", start=0, severity=0.5
                             ).effect["decay_rate_multiplier"] == 5.5
        assert UtilityLoss(id="u", unit="HC", start=0, severity=0.6,
                           labels={"utility": "steam"}
                           ).effect["capacity_multiplier"] == pytest.approx(0.4)


# ----------------------------------------------------------------- Scheduler
class TestScheduler:
    def _faults(self):
        return [
            Fouling(id="f1", unit="SC", start=10.0, end=20.0, severity=0.5),
            PumpTrip(id="f2", unit="CDU", start=30.0, end=None, severity=1.0),
        ]

    def test_active_faults(self):
        s = Scheduler(self._faults())
        assert s.active_faults(5.0) == []
        assert [f.id for f in s.active_faults(15.0)] == ["f1"]
        assert [f.id for f in s.active_faults(50.0)] == ["f2"]

    def test_events_inject_and_clear_once(self):
        s = Scheduler(self._faults(), dt=1.0)
        events = []
        for step in range(1, 61):
            events.extend(s.events(float(step)))
        injects = [(a, f.id) for a, f in events if a == "inject"]
        clears = [(a, f.id) for a, f in events if a == "clear"]
        assert injects == [("inject", "f1"), ("inject", "f2")]
        assert clears == [("clear", "f1")]  # f2 never ends

    def test_events_timing_window(self):
        s = Scheduler(self._faults(), dt=1.0)
        assert [f.id for a, f in s.events(10.0) if a == "inject"] == ["f1"]
        assert s.events(10.5) == []
        assert [f.id for a, f in s.events(20.0) if a == "clear"] == ["f1"]

    def test_reset_replays(self):
        s = Scheduler(self._faults(), dt=1.0)
        s.events(10.0)
        s.reset()
        assert [a for a, _ in s.events(10.0)] == ["inject"]

    def test_mock_unit_consumes_faults(self):
        """Engine pattern: duck-typed mock unit applies/clears fault effects."""

        class MockUnit:
            def __init__(self, name):
                self.name = name
                self.effects = []

            def apply_fault(self, fault):
                self.effects.append(fault.effect)

            def clear_fault(self, fault_id):
                self.effects = [e for e in self.effects
                                if e.get("fault_id") != fault_id]

            def sensors(self):
                return {"T.01": 640.0}

            def actuators(self):
                return {"V.01": 50.0}

        unit = MockUnit("CDU")
        sched = Scheduler(self._faults(), dt=1.0)
        applied = 0
        for step in range(1, 61):
            for action, fault in sched.events(float(step)):
                if action == "inject":
                    unit.apply_fault(fault)
                    applied += 1
                else:
                    unit.clear_fault(fault.id)
        assert applied == 2
        assert len(unit.sensors()) == 1 and len(unit.actuators()) == 1
