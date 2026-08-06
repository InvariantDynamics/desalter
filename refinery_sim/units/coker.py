"""DelayedCoker: resid -> gas/LPG/naphtha/LCGO/coke with drum-cycle modifier. SPEC §4."""
from __future__ import annotations

import math

from ..core.stream import Stream
from ..core.unit import UnitBase

BASE_YIELDS = {"FUEL_GAS": 0.10, "LPG": 0.05, "NAPHTHA": 0.15,
               "VGO": 0.45,   # LCGO
               "COKE": 0.25}


class DelayedCoker(UnitBase):
    """Outputs: gas, lpg, naphtha, lcgo, coke."""

    ACTUATOR_ATTRS = {"DRUM.SP.01": "T_sp"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_drum = float(self.params.get("T_drum_init", 760.0))
        self.T_sp = float(self.params.get("T_drum_sp", 775.0))
        self.tau = float(self.params.get("tau_drum", 600.0))
        self.cycle_period = float(self.params.get("cycle_period", 16.0 * 3600.0))  # s
        self.T_coil = float(self.params.get("T_coil_init", 770.0))

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        self.T_drum = self.first_order(self.T_drum, self.T_sp, self.tau, dt)
        # simplified drum switching: slow sinusoidal yield modifier
        phase = 2.0 * math.pi * (t % self.cycle_period) / self.cycle_period
        mod = 1.0 + 0.05 * math.sin(phase)
        T_factor = min(1.1, max(0.85, (self.T_drum - 273.15) / 490.0))

        out = {p: {"flow": 0.0, "comp": {}} for p in ("gas", "lpg", "naphtha", "lcgo", "coke")}
        for comp_name, w in BASE_YIELDS.items():
            port = {"FUEL_GAS": "gas", "LPG": "lpg", "NAPHTHA": "naphtha",
                    "VGO": "lcgo", "COKE": "coke"}[comp_name]
            mass = feed.flow * w * (mod if port != "coke" else (2.0 - mod)) * T_factor
            self._add(out[port], comp_name, mass)
        # renormalize to conserve feed mass exactly
        total = sum(o["flow"] for o in out.values())
        if total > 0:
            scale = feed.flow / total
            for o in out.values():
                o["flow"] *= scale
                for k in o["comp"]:
                    o["comp"][k] *= scale

        T_out = {"gas": 320.0, "lpg": 330.0, "naphtha": 360.0, "lcgo": 470.0, "coke": 480.0}
        for port, o in out.items():
            comp = {k: v / o["flow"] for k, v in o["comp"].items()} if o["flow"] > 0 else {}
            self.outputs[port] = Stream(flow=o["flow"], T=T_out[port], P=feed.P or 300.0, comp=comp)

    @staticmethod
    def _add(bucket, comp_name, mass):
        if mass > 0:
            bucket["flow"] += mass
            bucket["comp"][comp_name] = bucket["comp"].get(comp_name, 0.0) + mass

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "DRUM.T.01": self._noisy("T", self.T_drum, tag="DRUM.T.01"),
            "COIL.T.01": self._noisy("T", self.T_coil, tag="COIL.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "DRUM.LEVEL.01": self._noisy("LEVEL", 55.0 + 5.0 * math.sin(self.t_dummy), tag="DRUM.LEVEL.01"),
        }

    @property
    def t_dummy(self) -> float:
        return getattr(self, "_last_t", 0.0)

    def actuators(self) -> dict[str, float]:
        return {"DRUM.SP.01": self.T_sp, "CYCLE.PERIOD.01": self.cycle_period}
