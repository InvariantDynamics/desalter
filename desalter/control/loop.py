"""ControlLoop glue (SPEC §3.4): binds a PID to a unit measurement + actuator.

The engine calls ``loop.step(dt=..., t=..., sim=...)`` once per step. The loop
reads the measurement from the unit's sensor dict (noisy, fault-affected — as
a real controller would see it), computes the PID output, and drives the unit
actuator/setpoint via ``UnitBase.set_actuator``.

Config contract (duck-typed, matches scenarios.loader.ControlLoopConfig):
    name, unit, measurement, actuator, setpoint, kp, ki, kd, output_limits
"""
from __future__ import annotations

from typing import Any

from .pid import PID


class ControlLoop:
    """One PID loop: unit sensor tag-suffix -> PID -> unit actuator tag-suffix."""

    def __init__(self, config: Any) -> None:
        get = (lambda k, d=None: config.get(k, d)) if isinstance(config, dict) \
            else (lambda k, d=None: getattr(config, k, d))
        self.name = str(get("name", "loop"))
        self.unit_name = str(get("unit"))
        self.measurement = str(get("measurement"))
        self.actuator = str(get("actuator"))
        limits = tuple(get("output_limits", (0.0, 100.0)))
        self.pid = PID(setpoint=float(get("setpoint")),
                       kp=float(get("kp", 1.0)), ki=float(get("ki", 0.0)),
                       kd=float(get("kd", 0.0)),
                       output_limits=(float(limits[0]), float(limits[1])))
        self.output = self.pid.setpoint  # last commanded value (for observability)

    def step(self, dt: float, t: float = 0.0, sim: Any = None) -> float | None:
        """Read measurement, update PID, drive actuator. Returns PID output."""
        if sim is None:
            return None
        unit = sim.units.get(self.unit_name)
        if unit is None:
            return None
        measured = unit.sensors().get(self.measurement)
        if measured is None:
            return None
        self.output = self.pid.update(float(measured), dt)
        unit.set_actuator(self.actuator, self.output)
        return self.output

    # Some engine versions call ``update``; keep the same signature.
    def update(self, dt: float, t: float = 0.0, sim: Any = None) -> float | None:
        return self.step(dt=dt, t=t, sim=sim)
