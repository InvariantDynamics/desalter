"""Fault library (SPEC §3.5).

Fault base contract:

    class Fault(ABC):
        id: str; fault_type: str; unit: str; start: float; end: float | None
        severity: float  # 0..1
        labels: dict     # extra columns for dataset

Units consume faults through ``UnitBase.apply_fault(fault)`` /
``clear_fault(fault_id)`` (duck-typed); faults expose a descriptive ``effect``
dict so units know what to perturb.
"""
from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field
from typing import Any, ClassVar


@dataclass
class Fault(ABC):
    """Base class for all process faults (SPEC §3.5)."""

    id: str
    unit: str
    start: float
    end: float | None = None
    severity: float = 1.0
    description: str = ""
    labels: dict[str, Any] = field(default_factory=dict)

    fault_type: ClassVar[str] = "Fault"

    def __post_init__(self) -> None:
        if not 0.0 <= self.severity <= 1.0:
            raise ValueError(f"severity must be in [0, 1], got {self.severity}")
        if self.end is not None and self.end < self.start:
            raise ValueError(f"fault end ({self.end}) precedes start ({self.start})")
        self.labels.setdefault("fault_type", self.fault_type)
        self.labels.setdefault("unit", self.unit)

    def is_active(self, t: float) -> bool:
        """True if the fault is within its active window at time t."""
        return t >= self.start and (self.end is None or t < self.end)

    @property
    def effect(self) -> dict[str, Any]:
        """Machine-readable description of the effect for the target unit."""
        return {"kind": self.fault_type, "severity": self.severity}


class Fouling(Fault):
    """Heat-exchanger / coil fouling: heat-transfer coefficient decays by severity."""

    fault_type: ClassVar[str] = "Fouling"

    @property
    def effect(self) -> dict[str, Any]:
        # UA multiplier: severity 1 -> 40% loss of heat transfer.
        return {"kind": self.fault_type, "severity": self.severity,
                "ua_multiplier": 1.0 - 0.4 * self.severity}


class PumpTrip(Fault):
    """Pump trip: flow through the pump drops to (1 - severity) of normal."""

    fault_type: ClassVar[str] = "PumpTrip"

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "flow_multiplier": 1.0 - self.severity}


class ValveStiction(Fault):
    """Control valve stiction: adds a deadband to the named valve actuator."""

    fault_type: ClassVar[str] = "ValveStiction"

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "stiction_pct": 10.0 * self.severity}


class SensorDrift(Fault):
    """Sensor drift: measurement ramps away from truth.

    ``rate_per_hour`` (in ``labels``) gives full-scale drift per hour at
    severity 1; default 2%/h. Sign given by ``direction`` (+1/-1, default +1).
    """

    fault_type: ClassVar[str] = "SensorDrift"

    def drift_fraction(self, t: float) -> float:
        """Fractional drift accumulated at time t (0 before start)."""
        if not self.is_active(t):
            return 0.0
        rate = float(self.labels.get("rate_per_hour", 0.02)) * self.severity
        direction = float(self.labels.get("direction", 1.0))
        return direction * rate * (t - self.start) / 3600.0

    def sensor_offset(self, tag: str, t: float, reading: float = 0.0) -> float:
        """Absolute drift offset for a sensor reading (UnitBase._noisy hook).

        If ``labels['tag']`` is set, only tags ending with it are affected.
        """
        target = self.labels.get("tag")
        if target and not str(tag).upper().endswith(str(target).upper()):
            return 0.0
        return float(reading) * self.drift_fraction(t)

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "rate_per_hour": float(self.labels.get("rate_per_hour", 0.02)),
                "direction": float(self.labels.get("direction", 1.0))}


class SensorBias(Fault):
    """Sensor bias: constant fractional/absolute offset on a measurement.

    ``bias_fraction`` (in ``labels``) is the fractional offset at severity 1
    (default +0.05, i.e. +5% of reading).
    """

    fault_type: ClassVar[str] = "SensorBias"

    def bias(self) -> float:
        """Fractional bias applied to the reading."""
        return float(self.labels.get("bias_fraction", 0.05)) * self.severity

    def sensor_offset(self, tag: str, t: float, reading: float = 0.0) -> float:
        """Absolute bias offset for a sensor reading (UnitBase._noisy hook)."""
        if not self.is_active(t):
            return 0.0
        target = self.labels.get("tag")
        if target and not str(tag).upper().endswith(str(target).upper()):
            return 0.0
        return float(reading) * self.bias()

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "bias_fraction": self.bias()}


class FeedChange(Fault):
    """Feed rate/quality change: scales feed flow and optionally perturbs quality.

    ``flow_factor`` (in ``labels``) scales the feed (default 1 - 0.3*severity).
    """

    fault_type: ClassVar[str] = "FeedChange"

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "flow_factor": float(self.labels.get(
                    "flow_factor", 1.0 - 0.3 * self.severity))}


class CatalystDecay(Fault):
    """Accelerated catalyst deactivation (e.g. FCC, reformer).

    ``decay_rate_multiplier`` (in ``labels``) multiplies the natural decay rate
    (default 1 + 9*severity, i.e. up to 10x).
    """

    fault_type: ClassVar[str] = "CatalystDecay"

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "decay_rate_multiplier": float(self.labels.get(
                    "decay_rate_multiplier", 1.0 + 9.0 * self.severity))}


class UtilityLoss(Fault):
    """Loss/degradation of a utility (steam, cooling, power, H2 supply).

    ``utility`` (in ``labels``) names the utility (default "steam"); capacity
    is reduced to (1 - severity) of normal.
    """

    fault_type: ClassVar[str] = "UtilityLoss"

    @property
    def effect(self) -> dict[str, Any]:
        return {"kind": self.fault_type, "severity": self.severity,
                "utility": self.labels.get("utility", "steam"),
                "capacity_multiplier": 1.0 - self.severity}


FAULT_TYPES: dict[str, type[Fault]] = {
    f.fault_type: f
    for f in (Fouling, PumpTrip, ValveStiction, SensorDrift, SensorBias,
              FeedChange, CatalystDecay, UtilityLoss)
}
