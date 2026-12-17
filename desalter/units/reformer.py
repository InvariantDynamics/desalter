"""NaphthaReformer: naphtha -> reformate (BTX-rich) + H2 byproduct. SPEC §4."""
from __future__ import annotations

import math

from ..core.stream import Stream
from ..core.unit import UnitBase


class NaphthaReformer(UnitBase):
    """Outputs: reformate, h2, gas. H2 yield 2-4 wt% of feed at design severity."""

    ACTUATOR_ATTRS = {"REACTOR.SP.01": "T_sp"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_wait = float(self.params.get("T_init", 720.0))
        self.T_sp = float(self.params.get("T_sp", 773.0))  # ~500 C design
        self.tau = float(self.params.get("tau", 240.0))
        self.h2_yield = 0.0

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        self.T_wait = self.first_order(self.T_wait, self.T_sp, self.tau, dt)
        T_C = self.T_wait - 273.15
        severity = 1.0 / (1.0 + math.exp(-(T_C - 490.0) / 10.0))  # 0..1, 0.5 @ 490C
        # H2 yield 2-4 wt% of feed across severity range
        self.h2_yield = feed.flow * (0.02 + 0.02 * severity)
        gas_yield = feed.flow * (0.03 + 0.03 * severity)
        reformate_flow = feed.flow - self.h2_yield - gas_yield
        btx_frac = min(0.85, 0.45 + 0.25 * severity)  # aromatics content of reformate

        self.outputs["reformate"] = Stream(
            flow=reformate_flow, T=320.0, P=feed.P or 500.0,
            comp={"BTX": btx_frac, "NAPHTHA": 1.0 - btx_frac})
        self.outputs["h2"] = Stream(flow=self.h2_yield, T=320.0, P=feed.P or 500.0,
                                    comp={"H2": 0.92, "FUEL_GAS": 0.08})
        self.outputs["gas"] = Stream(flow=gas_yield, T=310.0, P=feed.P or 500.0,
                                     comp={"FUEL_GAS": 1.0})

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_wait, tag="REACTOR.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "H2.FLOW.01": self._noisy("FLOW", self.h2_yield, tag="H2.FLOW.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"REACTOR.SP.01": self.T_sp}
