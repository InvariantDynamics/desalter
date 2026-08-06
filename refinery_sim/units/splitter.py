"""FlowSplitter: splits one mixed feed into named output ports by fraction.

Integration helper (SPEC §5): the default flowsheet forks naphtha between
Reformer and SteamCracker, and the reformer H2 between H2 consumers. Each
output port carries ``fraction * feed`` with unchanged T/P/composition, so
mass is conserved exactly when the fractions sum to 1.
"""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase


class FlowSplitter(UnitBase):
    """params: ``splits`` = {out_port: fraction}. Inputs: any (mixed)."""

    def __init__(self, name, params):
        super().__init__(name, params)
        self.splits = {str(k): float(v)
                       for k, v in (self.params.get("splits") or {"out": 1.0}).items()}

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        for port, frac in self.splits.items():
            self.outputs[port] = Stream(flow=feed.flow * frac, T=feed.T, P=feed.P,
                                        comp=dict(feed.comp))

    def sensors(self) -> dict[str, float]:
        return {"FEED.FLOW.01": self._noisy("FLOW", self.feed().flow, tag="FEED.FLOW.01")}

    def actuators(self) -> dict[str, float]:
        return {f"SPLIT.{p.upper()}.01": f for p, f in self.splits.items()}
