"""Sulfur block: AmineUnit + ClausUnit + TGTU combined. SPEC §4.

All H2S-bearing streams enter via any input port. Recovery = claus (~95%) x
TGTU (~99%). The 'sulfur' output carries the recovered elemental-sulfur mass
(represented with the H2S pseudo-component key to stay within the fixed slate).
"""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase

H2S_TO_S = 32.06 / 34.08


class SulfurUnit(UnitBase):
    """Outputs: sulfur, tailgas."""

    ACTUATOR_ATTRS = {"CLAUS.RECOVERY.01": "claus_recovery", "TGTU.RECOVERY.01": "tgtu_recovery"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.claus_recovery = float(self.params.get("claus_recovery", 0.95))
        self.tgtu_recovery = float(self.params.get("tgtu_recovery", 0.99))
        self.T_reactor = float(self.params.get("T_reactor", 570.0))
        self.sulfur_rate = 0.0
        self.emission_rate = 0.0

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        h2s_in = feed.component_flow("H2S")
        recovery = self.claus_recovery * self.tgtu_recovery
        # UtilityLoss fault degrades TGTU recovery
        recovery *= (1.0 - 0.5 * self.fault_severity("UtilityLoss"))
        self.sulfur_rate = h2s_in * recovery * H2S_TO_S
        self.emission_rate = h2s_in * (1.0 - recovery)
        remainder = feed.flow - h2s_in

        self.outputs["sulfur"] = Stream(flow=self.sulfur_rate, T=420.0, P=150.0,
                                        comp={"H2S": 1.0})  # recovered S mass (slate proxy)
        tail_comp = {"H2S": self.emission_rate}
        for k, v in feed.comp.items():
            if k != "H2S" and v > 0:
                tail_comp[k] = remainder * v / max(1e-12, 1.0 - feed.comp.get("H2S", 0.0))
        tail_comp = {k: v for k, v in tail_comp.items() if v > 0}
        self.outputs["tailgas"] = Stream(flow=sum(tail_comp.values()), T=450.0, P=120.0,
                                         comp=tail_comp)

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_reactor, tag="REACTOR.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "SULFUR.FLOW.01": self._noisy("FLOW", self.sulfur_rate, tag="SULFUR.FLOW.01"),
            "EMISSION.H2S.01": self._noisy("FLOW", self.emission_rate, tag="EMISSION.H2S.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"CLAUS.RECOVERY.01": self.claus_recovery, "TGTU.RECOVERY.01": self.tgtu_recovery}
