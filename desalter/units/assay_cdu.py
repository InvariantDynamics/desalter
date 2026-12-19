"""AssayCDU: crude distillation at pseudo-component resolution with equilibrium flash state.

Unlike the lumped ``CrudeUnit`` (six fixed slate bins with sharp boundaries
and a fixed 55/40/5 vacuum smear), this unit consumes an assay-characterized
feed: registered pseudo-components (or the fixed slate) are distributed over
product TBP windows with Gaussian (erf) overlap — the documented DWSIM
Shortcut CDU formula — and the feed is flashed at the furnace outlet to give
a physical vapor fraction and the vacuum-section recovery readout.

v1 product flows come from the cut windows (validated against the oracle
fixture); the equilibrium flashes report state (furnace vapor fraction, VDU
recovery) and become product-flow inputs in v2, once the recorded DWSIM
rigorous-column fixture exists to validate that change against.

Provider selection is explicit: ``params.provider`` = "ideal" (default,
pure Python) or "neqsim". Flashes are cached by (T, P, composition); the
furnace temperature is dynamic, so caching keeps long runs deterministic and
cheap.
"""
from __future__ import annotations

from ..core.stream import Stream
from ..core.unit import UnitBase
from ..oracle.generate import erf_cut_weights
from ..thermo.registry import lookup_pseudo_component

_DEFAULT_TB = 500.0  # matches core.components default
DEFAULT_PRODUCTS = ("lpg", "naphtha", "kerosene", "diesel", "lvgo", "hvgo", "resid")
DEFAULT_CUTS_K = (340.0, 460.0, 540.0, 650.0, 720.0, 810.0)


def _component_tb(component: str) -> float:
    pc = lookup_pseudo_component(component)
    if pc is not None:
        return pc.tb_k
    from ..core.components import COMPONENTS
    return COMPONENTS.get(component, {}).get("tb", _DEFAULT_TB)


class AssayCDU(UnitBase):
    """CDU+VDU with assay-resolution cut drawing and equilibrium flash state."""

    ACTUATOR_ATTRS = {"FURNACE.SP.01": "T_sp", "FEED.VALVE.01": "feed_valve"}

    PORTS = list(DEFAULT_PRODUCTS)

    def __init__(self, name, params):
        super().__init__(name, params)
        self.T_furnace = float(self.params.get("T_furnace_init", 580.0))
        self.T_sp = float(self.params.get("T_furnace_sp", 643.0))
        self.tau_furnace = float(self.params.get("tau_furnace", 300.0))
        self.feed_valve = float(self.params.get("feed_valve", 100.0))
        self.P_flash = float(self.params.get("P_flash_kPa", 180.0))
        self.T_vac = float(self.params.get("T_vac_K", 670.0))
        self.P_vac = float(self.params.get("P_vac_kPa", 12.0))
        self.products = tuple(self.params.get("products", DEFAULT_PRODUCTS))
        self.cut_points = tuple(float(c) for c in self.params.get("cut_points_K", DEFAULT_CUTS_K))
        if len(self.cut_points) != len(self.products) - 1:
            raise ValueError("cut_points_K must have one fewer entries than products")
        self.sigma = float(self.params.get("cut_overlap_sigma_K", 10.0))
        self._provider_name = str(self.params.get("provider", "ideal"))
        self._provider = None
        self._flash_cache: dict = {}
        self.vapor_fraction = 0.0
        self.vdu_recovery = 0.0

    def _get_provider(self):
        if self._provider is None:
            if self._provider_name == "neqsim":
                from ..thermo.neqsim import NeqSimThermo
                self._provider = NeqSimThermo()
            else:
                from ..thermo import IdealThermo
                self._provider = IdealThermo()
        return self._provider

    def _flash(self, stream: Stream, T: float, P: float):
        """Flash with caching: the furnace state evolves slowly, and a flash is
        a pure function of (T, P, composition)."""
        key = (round(T, 3), round(P, 3), tuple(sorted(stream.comp.items())))
        hit = self._flash_cache.get(key)
        if hit is None:
            hit = self._get_provider().flash(stream.copy(T=T, P=P))
            if len(self._flash_cache) > 512:
                self._flash_cache.clear()
            self._flash_cache[key] = hit
        return hit

    def step(self, dt: float, t: float) -> None:
        feed = self.feed()
        tau = self.tau_furnace * (1.0 + 2.0 * self.fault_severity("Fouling"))
        self.T_furnace = self.first_order(self.T_furnace, self.T_sp, tau, dt)

        if feed.flow <= 0.0 or not feed.comp:
            for port in self.products:
                self.outputs[port] = Stream(flow=0.0, T=self.T_furnace, P=self.P_flash, comp={})
            self.vapor_fraction = 0.0
            self.vdu_recovery = 0.0
            return

        # Furnace-outlet equilibrium state (sensor-facing in v1).
        flashed = self._flash(feed, self.T_furnace, self.P_flash)
        self.vapor_fraction = flashed.vapor_fraction

        # Cut drawing: erf-window assignment over the feed composition.
        flows = {p: 0.0 for p in self.products}
        tbp_mass = {p: 0.0 for p in self.products}
        comp_acc: dict[str, dict[str, float]] = {p: {} for p in self.products}
        for component, mass_frac in feed.comp.items():
            weights = erf_cut_weights(_component_tb(component), list(self.cut_points), self.sigma)
            for k, product in enumerate(self.products):
                mass = feed.flow * mass_frac * weights[k]
                if mass <= 0.0:
                    continue
                flows[product] += mass
                tbp_mass[product] += mass * _component_tb(component)
                comp_acc[product][component] = comp_acc[product].get(component, 0.0) + mass

        # VDU recovery readout: equilibrium flash of the resid window at vacuum
        # conditions. v1 reports the recovery; product routing is unchanged.
        resid_comp = comp_acc.get(self.products[-1], {})
        resid_flow = flows[self.products[-1]]
        if resid_flow > 0.0 and resid_comp:
            resid_stream = Stream(flow=resid_flow, T=self.T_vac, P=self.P_vac,
                                  comp={c: m / resid_flow for c, m in resid_comp.items()})
            self.vdu_recovery = self._flash(resid_stream, self.T_vac, self.P_vac).vapor_fraction
        else:
            self.vdu_recovery = 0.0

        for product in self.products:
            flow = flows[product]
            if flow <= 0.0:
                self.outputs[product] = Stream(flow=0.0, T=self.T_furnace, P=self.P_flash, comp={})
                continue
            T_out = tbp_mass[product] / flow
            comp = {c: m / flow for c, m in comp_acc[product].items()}
            self.outputs[product] = Stream(flow=flow, T=T_out, P=self.P_flash, comp=comp)

    def sensors(self) -> dict[str, float]:
        feed = self.feed()
        return {
            "FURNACE.T.01": self._noisy("T", self.T_furnace, tag="FURNACE.T.01"),
            "FEED.FLOW.01": self._noisy("FLOW", feed.flow, tag="FEED.FLOW.01"),
            "FEED.P.01": self._noisy("P", feed.P, tag="FEED.P.01"),
            "FLASH.VF.01": self._noisy("DEFAULT", self.vapor_fraction, tag="FLASH.VF.01"),
            "VDU.RECOVERY.01": self._noisy("DEFAULT", self.vdu_recovery, tag="VDU.RECOVERY.01"),
        }

    def actuators(self) -> dict[str, float]:
        return {"FURNACE.SP.01": self.T_sp, "FEED.VALVE.01": self.feed_valve}
