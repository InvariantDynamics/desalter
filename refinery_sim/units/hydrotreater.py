"""Hydrotreater: S/N removal %, small H2 consumption, H2S in offgas. SPEC §4."""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase


class Hydrotreater(UnitBase):
    """Inputs: feed, h2. Outputs: product, offgas."""

    ACTUATOR_ATTRS = {"REACTOR.SP.01": "T_sp"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_bed = float(self.params.get("T_bed_init", 580.0))
        self.T_sp = float(self.params.get("T_bed_sp", 590.0))
        self.tau = float(self.params.get("tau_bed", 240.0))
        self.sulfur_wt = float(self.params.get("sulfur_wt", 0.01))   # feed S mass frac
        self.removal = float(self.params.get("removal", 0.97))
        self.h2_per_s = float(self.params.get("h2_per_s", 0.063))    # kg H2 per kg S (H2S + sat.)
        self.h2s_prod = 0.0
        self.h2_used = 0.0

    def step(self, dt: float, t: float) -> None:
        feed = self.inputs.get("feed") or self.feed()
        h2s = self.inputs.get("h2") or Stream()
        self.T_bed = self.first_order(self.T_bed, self.T_sp, self.tau, dt)
        T_factor = min(1.0, max(0.5, (self.T_bed - 273.15) / 320.0))
        removal = self.removal * T_factor

        s_removed = feed.flow * self.sulfur_wt * removal
        self.h2s_prod = s_removed * (34.08 / 32.06)  # S + H2 -> H2S
        h2_bound = self.h2s_prod - s_removed         # H2 chemically bound in H2S (exact)
        self.h2_used = min(h2s.component_flow("H2"), h2_bound)

        # product loses the sulfur mass; bound H2 enters from the h2 stream
        prod = Stream(flow=max(0.0, feed.flow - s_removed),
                      T=self.T_bed - 100.0, P=feed.P or 3000.0, comp=dict(feed.comp))
        offgas_comp = {"H2S": self.h2s_prod,
                       "H2": max(0.0, h2s.component_flow("H2") - h2_bound)}
        offgas = Stream(flow=sum(offgas_comp.values()), T=320.0,
                        P=(feed.P or 3000.0) * 0.9, comp=offgas_comp)
        self.outputs["product"] = prod
        self.outputs["offgas"] = offgas

    def sensors(self) -> dict[str, float]:
        feed = self.inputs.get("feed") or self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_bed, tag="REACTOR.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "H2.FLOW.01": self._noisy("FLOW", (self.inputs.get("h2") or Stream()).flow, tag="H2.FLOW.01"),
            "OFFGAS.H2S.01": self._noisy("FLOW", self.h2s_prod, tag="OFFGAS.H2S.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"REACTOR.SP.01": self.T_sp}
