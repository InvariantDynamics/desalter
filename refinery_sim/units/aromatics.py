"""AromaticsComplex: reformate -> benzene/toluene/xylenes split. SPEC §4."""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase

SPLIT = {"benzene": 0.25, "toluene": 0.45, "xylene": 0.30}


class AromaticsComplex(UnitBase):
    """Outputs: benzene, toluene, xylene, raffinate."""

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        btx = feed.component_flow("BTX")
        for port, w in SPLIT.items():
            w_noisy = w * (1.0 + float(self.rng.normal(0.0, 0.01)))
            self.outputs[port] = Stream(flow=btx * w_noisy, T=320.0, P=feed.P or 200.0,
                                        comp={"BTX": 1.0})
        remainder = feed.flow - btx
        raff_comp = {k: v for k, v in feed.comp.items() if k != "BTX"}
        self.outputs["raffinate"] = Stream(flow=remainder, T=320.0, P=feed.P or 200.0,
                                           comp=raff_comp or {"NAPHTHA": 1.0})

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "BTX.FLOW.01": self._noisy("FLOW", feed.component_flow("BTX"), tag="BTX.FLOW.01"),
            "COL.T.01": self._noisy("T", 380.0, tag="COL.T.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"SPLIT.BENZENE.01": SPLIT["benzene"], "SPLIT.TOLUENE.01": SPLIT["toluene"],
                "SPLIT.XYLENE.01": SPLIT["xylene"]}
