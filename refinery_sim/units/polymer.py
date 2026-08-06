"""Polymerizer: ethylene->PE, propylene->PP; CSTR first-order conversion. SPEC §4."""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase

MONOMER = {"PE": "ETHYLENE", "PP": "PROPYLENE"}


class Polymerizer(UnitBase):
    """params: product ('PE'|'PP'). Inputs: feed (monomer), catalyst.
    Outputs: polymer, offgas. Polymer stream reuses the monomer key (slate proxy).
    """

    ACTUATOR_ATTRS = {"REACTOR.SP.01": "T_sp", "CAT.FLOW.01": "cat_rate"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.product = str(self.params.get("product", "PE")).upper()
        self.monomer = MONOMER.get(self.product, "ETHYLENE")
        self.T_rx = float(self.params.get("T_init", 350.0))
        self.T_sp = float(self.params.get("T_sp", 360.0 if self.product == "PE" else 345.0))
        self.tau = float(self.params.get("tau", 300.0))
        self.cat_rate = float(self.params.get("cat_rate", 1.0))   # relative catalyst feed
        self.conv = 0.0

    def step(self, dt: float, t: float) -> None:
        feed = self.inputs.get("feed") or self.feed()
        cat = self.inputs.get("catalyst")
        cat_factor = self.cat_rate * (cat.flow if cat and cat.flow > 0 else 1.0)
        self.T_rx = self.first_order(self.T_rx, self.T_sp, self.tau, dt)
        T_opt = self.T_sp
        T_factor = max(0.0, 1.0 - 0.02 * abs(self.T_rx - T_opt))
        target = min(0.98, 0.85 * min(cat_factor, 1.5) * T_factor)
        self.conv = self.first_order(self.conv, target, 600.0, dt)  # CSTR dynamics

        mono_in = feed.component_flow(self.monomer)
        other = feed.flow - mono_in
        poly = mono_in * self.conv
        unconv = mono_in - poly

        self.outputs["polymer"] = Stream(flow=poly, T=self.T_rx, P=feed.P or 2000.0,
                                         comp={self.monomer: 1.0})  # polymer mass, slate proxy
        self.outputs["offgas"] = Stream(flow=unconv + other, T=self.T_rx - 20.0,
                                        P=(feed.P or 2000.0) * 0.5,
                                        comp=feed.comp if (unconv + other) > 0 else {})

    def sensors(self) -> dict[str, float]:
        feed = self.inputs.get("feed") or self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_rx, tag="REACTOR.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "REACTOR.CONV.01": self._noisy("CONV", self.conv, tag="REACTOR.CONV.01"),
            "REACTOR.P.01": self._noisy("P", feed.P, tag="REACTOR.P.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"REACTOR.SP.01": self.T_sp, "CAT.FLOW.01": self.cat_rate}
