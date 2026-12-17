"""Deterministic duty/standby centrifugal-pump train for the Phase 1 demo.

The train is one flow-conserving process unit with two explicit subasset truth
states.  Hidden condition variables are available only through
``ground_truth_records``; ``sensors`` exposes noisy operational measurements.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.stream import Stream
from ..core.unit import UnitBase


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


@dataclass
class PumpTruthState:
    """Simulator-only state for one physical pump."""

    asset_id: str
    running: bool
    available: bool
    bearing_wear: float
    seal_damage: float
    cavitation: float = 0.0
    bearing_temperature_k: float = 318.15
    vibration_rms_mm_s: float = 1.3
    hydraulic_efficiency: float = 0.82
    delivered_flow_kg_s: float = 0.0
    recirculation_flow_kg_s: float = 0.0
    leak_flow_kg_s: float = 0.0
    discharge_pressure_kpa: float = 101.325


class PumpAsset:
    """Read-only physical-asset view used by the typed-interface exporter."""

    def __init__(self, train: DutyStandbyPumpTrain, asset_id: str):
        self.train = train
        self.name = asset_id

    def sensors(self) -> dict[str, float]:
        return self.train.sensors_for(self.name)

    def actuators(self) -> dict[str, float]:
        # Individual start/stop operations are intentionally not exposed.  A
        # transfer must be proposed as one guarded train-level operation.
        return {}


class DutyStandbyPumpTrain(UnitBase):
    """One inlet, two internal pumps, and mass-conserving output accounting."""

    PORTS = ["process", "recirculation", "leak"]
    ACTUATOR_ATTRS: dict[str, str] = {}

    def __init__(self, name: str, params: dict[str, Any]):
        merged = dict(params or {})
        noise = {
            "VIBRATION.RMS.01": 0.08,
            "SEAL.LEAK.FLOW.01": 0.003,
            "RUN.STATUS.01": 0.0,
            "AVAILABLE.STATUS.01": 0.0,
            "HYDRAULIC.EFFICIENCY.01": 0.004,
        }
        noise.update(merged.get("noise_sigma", {}))
        merged["noise_sigma"] = noise
        super().__init__(name, merged)

        self.rated_flow_kg_s = float(self.params.get("rated_flow_kg_s", 100.0))
        self.rated_head_kpa = float(self.params.get("rated_head_kpa", 620.0))
        self.ambient_temperature_k = float(self.params.get("ambient_temperature_k", 298.15))
        self.speed_pct = float(self.params.get("speed_pct", 100.0))
        self.degradation_active = False
        self.wear_rate_per_hour = float(self.params.get("wear_rate_per_hour", 0.9))
        self.seal_damage_rate_per_hour = float(
            self.params.get("seal_damage_rate_per_hour", 0.30)
        )
        self._last_t = 0.0

        self.pumps: dict[str, PumpTruthState] = {
            "P-101": PumpTruthState(
                asset_id="P-101",
                running=True,
                available=True,
                bearing_wear=float(self.params.get("p101_initial_bearing_wear", 0.12)),
                seal_damage=float(self.params.get("p101_initial_seal_damage", 0.02)),
            ),
            "P-102": PumpTruthState(
                asset_id="P-102",
                running=False,
                available=True,
                bearing_wear=float(self.params.get("p102_initial_bearing_wear", 0.04)),
                seal_damage=float(self.params.get("p102_initial_seal_damage", 0.01)),
            ),
        }
        self._views = {asset_id: PumpAsset(self, asset_id) for asset_id in self.pumps}

    def asset_view(self, asset_id: str) -> PumpAsset:
        return self._views[asset_id]

    def set_degradation_active(self, active: bool = True) -> None:
        """Enable the deterministic P-101 degradation stimulus."""

        self.degradation_active = bool(active)

    def step(self, dt: float, t: float) -> None:
        self._last_t = t + dt
        feed = self.feed()
        running = [pump for pump in self.pumps.values() if pump.running]
        demand_per_pump = feed.flow / len(running) if running else 0.0

        for pump in self.pumps.values():
            if (
                pump.asset_id == "P-101"
                and pump.running
                and pump.available
                and self.degradation_active
            ):
                pump.bearing_wear = _clamp(
                    pump.bearing_wear + self.wear_rate_per_hour * dt / 3600.0
                )
                pump.seal_damage = _clamp(
                    pump.seal_damage + self.seal_damage_rate_per_hour * dt / 3600.0
                )

            pump.cavitation = _clamp((pump.bearing_wear - 0.30) / 0.45)
            speed_fraction = self.speed_pct / 100.0 if pump.running and pump.available else 0.0
            pump.hydraulic_efficiency = _clamp(
                0.84 - 0.30 * pump.bearing_wear - 0.12 * pump.cavitation,
                0.35,
                0.86,
            )
            capacity = self.rated_flow_kg_s * speed_fraction * _clamp(
                1.08 - 0.36 * pump.bearing_wear - 0.15 * pump.cavitation,
                0.45,
                1.05,
            )
            admitted = min(demand_per_pump, capacity)
            pump.leak_flow_kg_s = admitted * 0.018 * pump.seal_damage
            pump.delivered_flow_kg_s = max(0.0, admitted - pump.leak_flow_kg_s)
            pump.recirculation_flow_kg_s = max(0.0, demand_per_pump - admitted)

            temperature_target = self.ambient_temperature_k + (
                7.0
                if not pump.running
                else 20.0 + 78.0 * pump.bearing_wear + 12.0 * pump.cavitation
            )
            pump.bearing_temperature_k = self.first_order(
                pump.bearing_temperature_k,
                temperature_target,
                120.0,
                dt,
            )
            vibration_target = (
                0.35
                if not pump.running
                else 1.25 + 10.0 * pump.bearing_wear + 2.5 * pump.cavitation
            )
            pump.vibration_rms_mm_s = self.first_order(
                pump.vibration_rms_mm_s,
                vibration_target,
                45.0,
                dt,
            )
            pump.discharge_pressure_kpa = (
                feed.P
                if not pump.running
                else feed.P
                + self.rated_head_kpa
                * speed_fraction**2
                * (pump.hydraulic_efficiency / 0.84)
            )

        delivered = sum(pump.delivered_flow_kg_s for pump in self.pumps.values())
        leaked = sum(pump.leak_flow_kg_s for pump in self.pumps.values())
        recirculated = max(0.0, feed.flow - delivered - leaked)
        active_pressures = [
            pump.discharge_pressure_kpa
            for pump in self.pumps.values()
            if pump.running and pump.available
        ]
        process_pressure = min(active_pressures) if active_pressures else feed.P
        self.outputs["process"] = feed.copy(flow=delivered, P=process_pressure)
        self.outputs["recirculation"] = feed.copy(flow=recirculated, P=feed.P)
        self.outputs["leak"] = feed.copy(flow=leaked, P=feed.P)

    def sensors_for(self, asset_id: str) -> dict[str, float]:
        pump = self.pumps[asset_id]
        return {
            "BEARING.T.01": self._noisy(
                "T", pump.bearing_temperature_k, tag=f"{asset_id}.BEARING.T.01"
            ),
            "VIBRATION.RMS.01": self._noisy(
                "DEFAULT", pump.vibration_rms_mm_s, tag="VIBRATION.RMS.01"
            ),
            "DISCHARGE.FLOW.01": self._noisy(
                "FLOW", pump.delivered_flow_kg_s, tag=f"{asset_id}.DISCHARGE.FLOW.01"
            ),
            "DISCHARGE.P.01": self._noisy(
                "P", pump.discharge_pressure_kpa, tag=f"{asset_id}.DISCHARGE.P.01"
            ),
            "SEAL.LEAK.FLOW.01": max(
                0.0,
                self._noisy(
                    "DEFAULT", pump.leak_flow_kg_s, tag="SEAL.LEAK.FLOW.01"
                ),
            ),
            "HYDRAULIC.EFFICIENCY.01": self._noisy(
                "DEFAULT", pump.hydraulic_efficiency, tag="HYDRAULIC.EFFICIENCY.01"
            ),
            "RUN.STATUS.01": float(pump.running),
            "AVAILABLE.STATUS.01": float(pump.available),
        }

    def sensors(self) -> dict[str, float]:
        readings: dict[str, float] = {}
        for asset_id in sorted(self.pumps):
            readings.update(
                {f"{asset_id}.{tag}": value for tag, value in self.sensors_for(asset_id).items()}
            )
        readings["TRAIN.PROCESS.FLOW.01"] = self._noisy(
            "FLOW", self.outputs.get("process", Stream()).flow, tag="TRAIN.PROCESS.FLOW.01"
        )
        return readings

    def actuators(self) -> dict[str, float]:
        return {}

    def typed_operation_specs(self) -> tuple[dict[str, Any], ...]:
        return (
            {
                "interaction_id": "switch-to-p102",
                "display_name": "Switch duty from P-101 to P-102",
                "mode": "control",
                "protocol": "ui",
                "safety": "guarded",
                "idempotent": True,
                "capability_id": "refinery.pump-train.switchover.propose",
                "contract_ref": "schema://refinery/intervention_proposal.v1",
                "policy_action": "typed-interface.refinery.pump-train.switch-duty",
                "execution_class": "approval_required",
                "description": (
                    "Atomic simulator-only duty transfer; requires evidence and authority approval."
                ),
            },
        )

    def ground_truth_records(self, time_s: float) -> list[dict[str, float | str | bool]]:
        """Return evaluation-only state; never route this through ``sensors``."""

        return [
            {
                "time_s": float(time_s),
                "asset_id": pump.asset_id,
                "running": pump.running,
                "available": pump.available,
                "bearing_wear": pump.bearing_wear,
                "seal_damage": pump.seal_damage,
                "cavitation": pump.cavitation,
                "bearing_temperature_k": pump.bearing_temperature_k,
                "vibration_rms_mm_s": pump.vibration_rms_mm_s,
                "hydraulic_efficiency": pump.hydraulic_efficiency,
                "delivered_flow_kg_s": pump.delivered_flow_kg_s,
                "leak_flow_kg_s": pump.leak_flow_kg_s,
                "discharge_pressure_kpa": pump.discharge_pressure_kpa,
            }
            for pump in self.pumps.values()
        ]

    def apply_simulator_switchover(self, target_asset_id: str) -> None:
        """Apply an already-authorized atomic transition inside the simulator."""

        target = self.pumps[target_asset_id]
        if target_asset_id != "P-102" or not target.available or target.running:
            raise ValueError("P-102 must be available standby")
        if not self.pumps["P-101"].running:
            raise ValueError("P-101 must be the active duty pump")
        self.pumps["P-101"].running = False
        target.running = True
