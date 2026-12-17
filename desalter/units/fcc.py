"""FluidCatCracker: riser conversion f(T, cat/oil, deactivation). SPEC §4."""
from __future__ import annotations

import math

from ..control.valve import Valve
from ..core.stream import Stream
from ..core.unit import UnitBase

# yields of CONVERTED material (wt fractions); gasoline share of total product
# must land in the 40-55 wt% acceptance band at design conversion (~0.75).
YIELDS = {"NAPHTHA": 0.58,   # gasoline
          "LPG": 0.20,
          "FUEL_GAS": 0.07,
          "COKE": 0.05,
          "DIESEL": 0.10}    # LCO


class FluidCatCracker(UnitBase):
    """Outputs: gasoline, lpg, gas, lco, slurry."""

    ACTUATOR_ATTRS = {"REACTOR.SP.01": "T_sp", "CATOIL.SP.01": "cat_oil",
                      "CAT.V.01": "cat_valve_cmd"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_riser = float(self.params.get("T_riser_init", 760.0))   # K (~487 C)
        self.T_sp = float(self.params.get("T_riser_sp", 793.0))        # K (~520 C)
        self.tau_riser = float(self.params.get("tau_riser", 120.0))
        self.cat_oil = float(self.params.get("cat_oil", 6.0))
        self.activity = float(self.params.get("activity_init", 0.95))
        self.k_decay = float(self.params.get("k_decay", 2.0e-6))       # 1/s base decay
        self.k_regen = float(self.params.get("k_regen", 5.0e-6))       # 1/s regeneration
        self.conv = 0.0
        self.T_regen = float(self.params.get("T_regen", 950.0))
        # Catalyst slide valve: first-order actuator (SPEC §2 control/valve.py).
        # 50% opening passes the nominal cat/oil ratio. ValveStiction faults
        # add a deadband via ``effect['stiction_pct']`` while active.
        self.cat_valve = Valve(
            tau=float(self.params.get("cat_valve_tau", 10.0)),
            position=float(self.params.get("cat_valve_init", 50.0)))
        self.cat_valve_cmd = float(self.params.get("cat_valve_init", 50.0))

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        sev_decay = 1.0 + 20.0 * self.fault_severity("CatalystDecay")
        dA = (-self.k_decay * sev_decay * self.activity
              + self.k_regen * (1.0 - self.activity))
        self.activity = min(1.0, max(0.2, self.activity + dA * dt))

        # Catalyst slide valve: stiction deadband from active ValveStiction
        # faults (0 when none), then track the commanded position.
        stiction = 0.0
        for f in self.active_faults:
            if getattr(f, "fault_type", None) == "ValveStiction":
                effect = getattr(f, "effect", {}) or {}
                stiction = max(stiction, float(effect.get("stiction_pct", 0.0)))
        self.cat_valve.stiction = stiction
        self.cat_valve.update(self.cat_valve_cmd, dt)
        # 50% opening -> nominal cat/oil; scale linearly with valve travel.
        cat_oil_eff = self.cat_oil * self.cat_valve.opening() / 0.5

        self.T_riser = self.first_order(self.T_riser, self.T_sp, self.tau_riser, dt)
        T_C = self.T_riser - 273.15
        base = 1.0 / (1.0 + math.exp(-(T_C - 495.0) / 12.0))           # ~0.5 @ 495C
        co_factor = min(1.15, cat_oil_eff / 6.0)
        self.conv = min(0.92, max(0.0, base * self.activity * co_factor / 0.475 * 0.75))

        conv_mass = feed.flow * self.conv
        out = {p: {"flow": 0.0, "comp": {}} for p in ("gasoline", "lpg", "gas", "lco", "slurry")}
        self._add(out["gasoline"], "NAPHTHA", conv_mass * YIELDS["NAPHTHA"])
        self._add(out["lpg"], "LPG", conv_mass * YIELDS["LPG"])
        self._add(out["gas"], "FUEL_GAS", conv_mass * YIELDS["FUEL_GAS"])
        self._add(out["lco"], "DIESEL", conv_mass * YIELDS["DIESEL"])
        unconv = feed.flow - conv_mass
        coke = conv_mass * YIELDS["COKE"]
        # unconverted VGO + coke leave as slurry to the regenerator/fuel pool
        self._add(out["slurry"], "VGO", unconv)
        self._add(out["slurry"], "COKE", coke)

        T_out = {"gasoline": 320.0, "lpg": 315.0, "gas": 310.0, "lco": 480.0, "slurry": 520.0}
        for port, o in out.items():
            comp = {k: v / o["flow"] for k, v in o["comp"].items()} if o["flow"] > 0 else {}
            self.outputs[port] = Stream(flow=o["flow"], T=T_out[port], P=feed.P or 250.0, comp=comp)

    @staticmethod
    def _add(bucket, comp_name, mass):
        if mass > 0:
            bucket["flow"] += mass
            bucket["comp"][comp_name] = bucket["comp"].get(comp_name, 0.0) + mass

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_riser, tag="REACTOR.T.01"),
            "REGEN.T.01": self._noisy("T", self.T_regen, tag="REGEN.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "CAT.ACT.01": self._noisy("ACT", self.activity, tag="CAT.ACT.01"),
            "REACTOR.CONV.01": self._noisy("CONV", self.conv, tag="REACTOR.CONV.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"REACTOR.SP.01": self.T_sp, "CATOIL.SP.01": self.cat_oil,
                "CAT.V.01": self.cat_valve.position}
