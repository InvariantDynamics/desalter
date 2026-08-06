"""CrudeUnit (CDU+VDU combined, cut-point yields). SPEC §4."""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase

# pseudo-component -> atmospheric cut
_ATM_CUT = {"FUEL_GAS": "lpg", "H2": "lpg", "LPG": "lpg", "NAPHTHA": "naphtha",
            "KEROSENE": "kerosene", "DIESEL": "diesel", "VGO": "vgo", "RESID": "resid",
            "H2S": "lpg", "ETHYLENE": "lpg", "PROPYLENE": "lpg", "BTX": "naphtha",
            "COKE": "resid"}
# vacuum section splits VGO/RESID into LVGO/HVGO + resid
_VAC_CUT = {"vgo": {"LVGO": 0.55, "HVGO": 0.40, "RESID": 0.05},
            "resid": {"LVGO": 0.0, "HVGO": 0.05, "RESID": 0.95}}


class CrudeUnit(UnitBase):
    """Outputs: lpg, naphtha, kerosene, diesel, lvgo, hvgo, resid."""

    ACTUATOR_ATTRS = {"FURNACE.SP.01": "T_sp", "FEED.VALVE.01": "feed_valve"}

    PORTS = ["lpg", "naphtha", "kerosene", "diesel", "lvgo", "hvgo", "resid"]

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_furnace = float(self.params.get("T_furnace_init", 580.0))  # K
        self.T_sp = float(self.params.get("T_furnace_sp", 630.0))
        self.tau_furnace = float(self.params.get("tau_furnace", 300.0))   # s
        self.cut_shift = float(self.params.get("cut_shift", 0.0))  # -1..1 shifts split to lighter cuts
        self.feed_valve = float(self.params.get("feed_valve", 100.0))  # % open

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        # furnace outlet temperature dynamics (Fouling fault slows heat-up)
        tau = self.tau_furnace * (1.0 + 2.0 * self.fault_severity("Fouling"))
        self.T_furnace = self.first_order(self.T_furnace, self.T_sp, tau, dt)

        yields = {p: {k: 0.0 for k in self.PORTS} for p in []}
        out = {k: {"flow": 0.0, "comp": {}} for k in self.PORTS}
        for comp_name, frac in feed.comp.items():
            cut = _ATM_CUT.get(comp_name, "resid")
            if cut in _VAC_CUT:
                for sub, w in _VAC_CUT[cut].items():
                    tgt = "lvgo" if sub == "LVGO" else ("hvgo" if sub == "HVGO" else "resid")
                    self._add(out[tgt], comp_name, feed.flow * frac * w)
            else:
                tgt = cut
                if self.cut_shift > 0 and cut in ("diesel", "vgo"):
                    tgt = "kerosene" if cut == "diesel" else "diesel"
                    self._add(out[tgt], comp_name, feed.flow * frac * min(self.cut_shift, 0.3))
                    self._add(out[cut], comp_name, feed.flow * frac * (1 - min(self.cut_shift, 0.3)))
                    continue
                self._add(out[tgt], comp_name, feed.flow * frac)

        T_out = {"lpg": 340.0, "naphtha": 400.0, "kerosene": 470.0, "diesel": 540.0,
                 "lvgo": 590.0, "hvgo": 610.0, "resid": 620.0}
        for port in self.PORTS:
            o = out[port]
            comp = {k: v / o["flow"] for k, v in o["comp"].items()} if o["flow"] > 0 else {}
            self.outputs[port] = Stream(flow=o["flow"], T=T_out[port], P=feed.P or 200.0, comp=comp)

    @staticmethod
    def _add(bucket: dict, comp_name: str, mass: float) -> None:
        if mass <= 0:
            return
        bucket["flow"] += mass
        bucket["comp"][comp_name] = bucket["comp"].get(comp_name, 0.0) + mass

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "FURNACE.T.01": self._noisy("T", self.T_furnace, tag="FURNACE.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "FEED.P.01": self._noisy("P", feed.P, tag="FEED.P.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"FURNACE.SP.01": self.T_sp, "FEED.VALVE.01": self.feed_valve}
