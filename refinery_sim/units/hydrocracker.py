"""Hydrocracker: conversion f(T, H2 partial pressure), H2 consumption. SPEC §4."""
from __future__ import annotations

import math

from ..core.stream import Stream
from ..core.unit import UnitBase

YIELDS = {"DIESEL": 0.50, "KEROSENE": 0.25, "NAPHTHA": 0.20, "FUEL_GAS": 0.05}
H2_PER_CONV = 0.03  # kg H2 per kg converted feed


class Hydrocracker(UnitBase):
    """Inputs: feed (VGO), h2. Outputs: diesel, kerosene, naphtha, gas, unconverted."""

    ACTUATOR_ATTRS = {"REACTOR.SP.01": "T_sp"}

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_bed = float(self.params.get("T_bed_init", 620.0))
        self.T_sp = float(self.params.get("T_bed_sp", 660.0))  # ~387 C
        self.tau = float(self.params.get("tau_bed", 300.0))
        self.h2_required = float(self.params.get("h2_required", 0.025))  # kg H2 / kg feed
        self.tau_util = float(self.params.get("tau_util", 900.0))  # s, utility recovery lag
        self.conv = 0.0
        self.h2_used = 0.0
        # UtilityLoss degrades H2 supply / recycle-compressor capacity; the
        # available capacity recovers with first-order dynamics once cleared.
        self.h2_capacity = 1.0

    def step(self, dt: float, t: float) -> None:
        feed = self.inputs.get("feed") or self.feed()
        h2s = self.inputs.get("h2") or Stream()
        self.T_bed = self.first_order(self.T_bed, self.T_sp, self.tau, dt)
        T_C = self.T_bed - 273.15
        base = 1.0 / (1.0 + math.exp(-(T_C - 375.0) / 8.0)) * 0.7
        # UtilityLoss (steam/power) cuts recycle-compressor / H2 capacity to
        # (1 - severity) of normal, with first-order recovery after clearing.
        cap_target = 1.0 - self.fault_severity("UtilityLoss")
        self.h2_capacity = self.first_order(self.h2_capacity, cap_target,
                                            self.tau_util, dt)
        h2_ratio = (h2s.component_flow("H2") / feed.flow) if feed.flow > 1e-9 else 0.0
        h2_ratio *= self.h2_capacity
        h2_factor = min(1.0, h2_ratio / self.h2_required) if self.h2_required > 0 else 1.0
        self.conv = min(0.95, max(0.0, base * h2_factor))

        conv_mass = feed.flow * self.conv
        self.h2_used = min(h2s.component_flow("H2"), conv_mass * H2_PER_CONV)
        out = {p: {"flow": 0.0, "comp": {}} for p in ("diesel", "kerosene", "naphtha", "gas", "unconverted")}
        for comp_name, w in YIELDS.items():
            port = {"DIESEL": "diesel", "KEROSENE": "kerosene", "NAPHTHA": "naphtha",
                    "FUEL_GAS": "gas"}[comp_name]
            self._add(out[port], comp_name, conv_mass * w)
        # chemically bound H2 leaves in the liquid products (mass closure)
        self._add(out["diesel"], "H2", self.h2_used)
        self._add(out["unconverted"], "VGO", feed.flow - conv_mass)
        # excess H2 leaves with the gas stream
        self._add(out["gas"], "H2", max(0.0, h2s.component_flow("H2") - self.h2_used))

        T_out = {"diesel": 380.0, "kerosene": 350.0, "naphtha": 320.0, "gas": 310.0, "unconverted": 390.0}
        for port, o in out.items():
            comp = {k: v / o["flow"] for k, v in o["comp"].items()} if o["flow"] > 0 else {}
            self.outputs[port] = Stream(flow=o["flow"], T=T_out[port], P=feed.P or 8000.0, comp=comp)

    @staticmethod
    def _add(bucket, comp_name, mass):
        if mass > 0:
            bucket["flow"] += mass
            bucket["comp"][comp_name] = bucket["comp"].get(comp_name, 0.0) + mass

    def sensors(self) -> dict[str, float]:
        feed = self.inputs.get("feed") or self.feed()
        return {
            "REACTOR.T.01": self._noisy("T", self.T_bed, tag="REACTOR.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "H2.FLOW.01": self._noisy("FLOW", (self.inputs.get("h2") or Stream()).flow, tag="H2.FLOW.01"),
            "REACTOR.CONV.01": self._noisy("CONV", self.conv, tag="REACTOR.CONV.01"),
            "REACTOR.P.01": self._noisy("P", feed.P, tag="REACTOR.P.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"REACTOR.SP.01": self.T_sp}
