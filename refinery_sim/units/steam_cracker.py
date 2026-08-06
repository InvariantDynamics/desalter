"""SteamCracker: naphtha + steam -> ethylene/propylene/etc., severity f(COT). SPEC §4."""
from __future__ import annotations

import math

from ..core.stream import Stream
from ..core.unit import UnitBase


class SteamCracker(UnitBase):
    """Inputs: feed (naphtha), steam. Outputs: ethylene, propylene, c4, pygas, fuel_gas, h2.

    Ethylene yield must be 25-35 wt% of naphtha feed at design severity (COT ~1123 K).
    """
    DESIGN_COT = 1123.0  # K (~850 C)
    ACTUATOR_ATTRS = {"COIL.SP.01": "T_sp", "STEAM.RATIO.01": "steam_ratio"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_coil = float(self.params.get("T_coil_init", 1000.0))
        self.T_sp = float(self.params.get("T_coil_sp", self.DESIGN_COT))
        self.tau = float(self.params.get("tau_coil", 180.0))
        self.steam_ratio = float(self.params.get("steam_ratio", 0.5))  # kg steam / kg feed
        self.c2_yield = 0.0

    def step(self, dt: float, t: float) -> None:
        feed = self.inputs.get("feed") or self.feed()
        steam = self.inputs.get("steam") or Stream(flow=feed.flow * self.steam_ratio, T=520.0,
                                                   P=feed.P or 300.0, comp={"FUEL_GAS": 1e-9})
        # Fouling fault reduces heat transfer -> coil outlet T target drops
        fouling = self.fault_severity("Fouling")
        T_target = self.T_sp * (1.0 - 0.08 * fouling)
        self.T_coil = self.first_order(self.T_coil, T_target, self.tau, dt)

        severity = 1.0 / (1.0 + math.exp(-(self.T_coil - self.DESIGN_COT) / 15.0))  # 0.5 at design
        self.c2_yield = feed.flow * (0.24 + 0.12 * severity)   # ~30 wt% at design
        c3_yield = feed.flow * (0.17 - 0.05 * severity)        # propylene drops with severity
        c4_yield = feed.flow * (0.07 - 0.02 * severity)
        h2_yield = feed.flow * (0.008 + 0.006 * severity)
        pygas_yield = feed.flow * (0.20 - 0.06 * severity)
        fg_yield = max(0.0, feed.flow - self.c2_yield - c3_yield - c4_yield - h2_yield - pygas_yield)

        steam_flow = steam.flow  # dilution steam leaves with fuel-gas/pyrolysis water (mass tracked)
        outs = {
            "ethylene": Stream(flow=self.c2_yield, T=310.0, P=feed.P or 250.0, comp={"ETHYLENE": 1.0}),
            "propylene": Stream(flow=c3_yield, T=310.0, P=feed.P or 250.0, comp={"PROPYLENE": 1.0}),
            "c4": Stream(flow=c4_yield, T=310.0, P=feed.P or 250.0, comp={"LPG": 1.0}),
            "pygas": Stream(flow=pygas_yield, T=330.0, P=feed.P or 250.0,
                            comp={"BTX": 0.6, "NAPHTHA": 0.4}),
            "h2": Stream(flow=h2_yield, T=310.0, P=feed.P or 250.0,
                         comp={"H2": 0.9, "FUEL_GAS": 0.1}),
            "fuel_gas": Stream(flow=fg_yield + steam_flow, T=340.0, P=feed.P or 250.0,
                               comp={"FUEL_GAS": 1.0}),
        }
        self.outputs.update(outs)

    def sensors(self) -> dict[str, float]:
        feed = self.inputs.get("feed") or self.feed()
        return {
            "COIL.T.01": self._noisy("T", self.T_coil, tag="COIL.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "C2.FLOW.01": self._noisy("FLOW", self.c2_yield, tag="C2.FLOW.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"COIL.SP.01": self.T_sp, "STEAM.RATIO.01": self.steam_ratio}
