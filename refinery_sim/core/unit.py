"""UnitBase abstract class (SPEC §3.3)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np

from .stream import Stream

# default 1-sigma noise per tag kind (kind is the middle part of the tag)
NOISE_SIGMA = {
    "T": 0.5,        # K
    "P": 2.0,        # kPa
    "FLOW": 0.005,   # relative
    "LEVEL": 0.2,    # %
    "COMP": 0.002,   # mass frac
    "ACT": 0.002,    # activity
    "CONV": 0.003,   # conversion
    "VALVE": 0.1,    # %
    "DEFAULT": 0.0,
}


class UnitBase(ABC):
    name: str

    def __init__(self, name: str, params: dict[str, Any]):
        self.name = name
        self.params = dict(params or {})
        self.inputs: dict[str, Stream] = {}
        self.outputs: dict[str, Stream] = {}
        self.active_faults: list[Any] = []  # duck-typed Fault objects (SPEC §3.5)
        self.rng = np.random.default_rng(self.params.get("seed", abs(hash(name)) % (2**32)))
        self._extra_sigma: dict[str, float] = self.params.get("noise_sigma", {})

    # ---- IO registration -------------------------------------------------
    def register_io(self, inputs: dict[str, Stream], outputs: dict[str, Stream]) -> None:
        self.inputs = inputs
        self.outputs = outputs

    # ---- dynamics --------------------------------------------------------
    @abstractmethod
    def step(self, dt: float, t: float) -> None:
        """Advance dynamics by dt (explicit Euler), update outputs."""

    # ---- instrumentation -------------------------------------------------
    def sensors(self) -> dict[str, float]:
        """tag-suffix -> value including noise + active sensor-fault effects."""
        return {}

    def actuators(self) -> dict[str, float]:
        """tag-suffix -> value (valve %, setpoints)."""
        return {}

    def _noisy(self, kind: str, value: float, t: float | None = None, tag: str = "") -> float:
        if t is None:
            t = float(getattr(self, "_last_t", 0.0))
        sigma = self._extra_sigma.get(tag) or NOISE_SIGMA.get(kind, 0.0)
        if kind == "FLOW":
            v = value + float(self.rng.normal(0.0, sigma * max(abs(value), 1e-9)))
        else:
            v = value + float(self.rng.normal(0.0, sigma))
        # sensor fault effects (duck typed): fault.sensor_offset(tag, t[, reading])
        for f in self.active_faults:
            fn = getattr(f, "sensor_offset", None)
            if callable(fn):
                full_tag = f"{self.name}.{tag}" if tag else self.name
                try:
                    v += float(fn(full_tag, t, v))
                except TypeError:
                    v += float(fn(full_tag, t))
        return v

    def set_actuator(self, tag_suffix: str, value: float) -> bool:
        """Drive an actuator/setpoint by tag suffix (control-loop hook).

        Returns True when the suffix maps to a writable attribute.
        """
        attr = self.ACTUATOR_ATTRS.get(tag_suffix)
        if attr is None:
            return False
        setattr(self, attr, float(value))
        return True

    # ---- faults ----------------------------------------------------------
    def apply_fault(self, fault: Any) -> None:
        if all(getattr(f, "id", None) != getattr(fault, "id", None) for f in self.active_faults):
            self.active_faults.append(fault)

    def clear_fault(self, fault_id: str) -> None:
        self.active_faults = [f for f in self.active_faults if getattr(f, "id", None) != fault_id]

    def fault_severity(self, fault_type: str) -> float:
        """Severity (0..1) of the strongest active fault of a given type."""
        sev = 0.0
        for f in self.active_faults:
            if getattr(f, "fault_type", None) == fault_type:
                sev = max(sev, float(getattr(f, "severity", 1.0)))
        return sev

    def has_fault(self, fault_type: str) -> bool:
        return any(getattr(f, "fault_type", None) == fault_type for f in self.active_faults)

    # ---- helpers ---------------------------------------------------------
    @staticmethod
    def first_order(state: float, target: float, tau: float, dt: float) -> float:
        """Explicit-Euler first-order approach of `state` to `target` with time constant tau."""
        if tau <= 0:
            return target
        return state + dt * (target - state) / tau

    def feed(self) -> Stream:
        """Mixed total feed over all registered inputs."""
        streams = [s for s in self.inputs.values() if s is not None]
        if not streams:
            return Stream()
        acc = streams[0]
        for s in streams[1:]:
            acc = acc.mix(s)
        return acc
