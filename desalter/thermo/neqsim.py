"""NeqSim-backed thermodynamic provider (optional).

Requires a Java 17+ runtime and the ``neqsim`` package::

    export JAVA_HOME=/path/to/jdk
    uv sync --extra neqsim

Pseudo-components are characterized as TBP fractions: normal boiling point and
molecular weight come from the slate, and a representative specific gravity is
supplied here. Real species on the slate (H2, H2S, ethylene, propylene) are
added by name so NeqSim's component database supplies their properties.

Like every provider this is a pure numerical backend: it owns no simulator
state, never mutates the input stream, and has no control authority. The JVM is
process-global, so instances share it.
"""
from __future__ import annotations

from ..core.components import component_data
from ..core.stream import Stream
from .assay import generate_pseudo_components
from .provider import PhaseState, ThermoProperties
from .registry import lookup_pseudo_component, register_pseudo_components

# Representative specific gravities for TBP-fraction characterization. These
# are screening values; a real assay characterization (Riazi-Daubert from Tb
# and MW) replaces them once assays drive the component slate.
PSEUDO_COMPONENT_SG: dict[str, float] = {
    "H2": 0.07,
    "FUEL_GAS": 0.45,
    "H2S": 0.79,
    "ETHYLENE": 0.57,
    "PROPYLENE": 0.61,
    "LPG": 0.55,
    "BTX": 0.87,
    "NAPHTHA": 0.72,
    "KEROSENE": 0.80,
    "DIESEL": 0.85,
    "VGO": 0.91,
    "RESID": 0.99,
    "COKE": 1.10,
}

_DEFAULT_MW = 100.0
_DEFAULT_SG = 0.85

# Slate species that exist in NeqSim's component database.
_REAL_COMPONENTS: dict[str, str] = {
    "H2": "hydrogen",
    "H2S": "H2S",
    "ETHYLENE": "ethylene",
    "PROPYLENE": "propene",
    "WATER": "water",
    "ETHANOL": "ethanol",
}

_SYSTEMS = {"srk": "SystemSrkEos", "nrtl": "SystemNRTL"}


class NeqSimThermo:
    """Deterministic NeqSim flash through JPype.

    ``system`` selects the thermodynamic model: ``"srk"`` (default, equation
    of state over TBP fractions) or ``"nrtl"`` (activity model for database
    components, used for polar systems such as water/ethanol).
    """

    name = "neqsim"

    def __init__(self, system: str = "srk") -> None:
        if system not in _SYSTEMS:
            raise ValueError(f"unknown NeqSim system {system!r}; expected one of {sorted(_SYSTEMS)}")
        self.system = system
        try:
            from neqsim import jneqsim
        except Exception as exc:  # ImportError or JVM startup failure
            raise RuntimeError(
                "NeqSimThermo requires the 'neqsim' extra and a Java 17+ runtime; "
                "set JAVA_HOME and run `uv sync --extra neqsim`"
            ) from exc
        self._j = jneqsim

    # -- internals ---------------------------------------------------------
    def _new_fluid(self, T: float, P_kPa: float):
        cls = getattr(self._j.thermo.system, _SYSTEMS[self.system])
        return cls(T, max(P_kPa, 1e-6) / 100.0)

    def _build(self, stream: Stream) -> tuple[object, list[str]]:
        # NeqSim pressures are bara; the simulator uses kPa.
        fluid = self._new_fluid(stream.T, stream.P)
        names: list[str] = []
        for component, mass_frac in stream.comp.items():
            if mass_frac <= 0.0:
                continue
            mw = _mw(component)
            moles = mass_frac / mw  # proportional to real moles
            real = _REAL_COMPONENTS.get(component)
            pc = lookup_pseudo_component(component)
            if real is not None:
                fluid.addComponent(real, moles)
            elif pc is not None:
                fluid.addTBPfraction(component, moles, pc.mw / 1000.0, pc.sg)
            elif self.system == "nrtl":
                raise ValueError(
                    f"NRTL supports database components only; {component!r} is neither "
                    "registered nor a known real species")
            else:
                fluid.addTBPfraction(component, moles, mw / 1000.0,
                                     PSEUDO_COMPONENT_SG.get(component, _DEFAULT_SG))
            names.append(component)
        fluid.setMixingRule("classic")
        return fluid, names

    def _flashed(self, stream: Stream) -> tuple[object, list[str]]:
        fluid, names = self._build(stream)
        ops = self._j.thermodynamicoperations.ThermodynamicOperations(fluid)
        ops.TPflash()
        fluid.initProperties()
        return fluid, names

    # -- ThermoProvider ----------------------------------------------------
    def flash(self, stream: Stream) -> PhaseState:
        T, P = stream.T, stream.P
        if stream.flow <= 0.0 or not stream.comp:
            return PhaseState(
                vapor=Stream(flow=0.0, T=T, P=P, comp={}),
                liquid=Stream(flow=0.0, T=T, P=P, comp=dict(stream.comp)),
                vapor_fraction=0.0,
            )

        fluid, names = self._flashed(stream)
        gas_mol: dict[str, float] = {}
        oil_mol: dict[str, float] = {}
        beta_gas = 0.0
        for i in range(fluid.getNumberOfPhases()):
            phase = fluid.getPhase(i)
            kind = str(phase.getType()).upper()
            beta = float(phase.getBeta())
            if kind == "GAS":
                beta_gas += beta
            for j, name in enumerate(names):
                x = float(phase.getComponent(j).getx())
                if kind == "GAS":
                    gas_mol[name] = x
                elif kind == "OIL":
                    oil_mol[name] = x

        if beta_gas <= 0.0:
            return PhaseState(
                vapor=Stream(flow=0.0, T=T, P=P, comp={}),
                liquid=Stream(flow=stream.flow, T=T, P=P, comp=dict(stream.comp)),
                vapor_fraction=0.0,
            )
        if beta_gas >= 1.0:
            return PhaseState(
                vapor=Stream(flow=stream.flow, T=T, P=P, comp=dict(stream.comp)),
                liquid=Stream(flow=0.0, T=T, P=P, comp={}),
                vapor_fraction=1.0,
            )

        # beta is molar; weight each phase by its molecular weight for the mass split.
        vapor_mass = beta_gas * _mixture_mw(gas_mol)
        liquid_mass = (1.0 - beta_gas) * _mixture_mw(oil_mol)
        total_mass = vapor_mass + liquid_mass
        vapor_flow = stream.flow * vapor_mass / total_mass if total_mass > 0.0 else 0.0
        return PhaseState(
            vapor=Stream(flow=vapor_flow, T=T, P=P, comp=_mass_fractions(gas_mol)),
            liquid=Stream(flow=stream.flow - vapor_flow, T=T, P=P, comp=_mass_fractions(oil_mol)),
            vapor_fraction=beta_gas,
        )

    def properties(self, stream: Stream) -> ThermoProperties:
        fluid, _ = self._flashed(stream)
        return ThermoProperties(
            mw=float(fluid.getMolarMass("kg/mol")) * 1000.0,  # kg/kmol
            cp=float(fluid.getCp("kJ/kgK")),
            density=float(fluid.getDensity("kg/m3")),
            h=float(fluid.getEnthalpy("kJ/kg")),
        )

    def fluid_from_assay(self, assay, T: float, P: float, n_cuts: int = 30):
        """Build a NeqSim fluid from an assay's generated pseudo-components.

        Registers the cuts so later ``Stream``-based flashes resolve their
        properties, and returns the unflashed fluid (T in K, P in kPa).
        """
        pcs = generate_pseudo_components(assay, n_cuts)
        register_pseudo_components(pcs)
        fluid = self._j.thermo.system.SystemSrkEos(T, max(P, 1e-6) / 100.0)
        for pc in pcs:
            fluid.addTBPfraction(pc.name, pc.mass_fraction / pc.mw,
                                 pc.mw / 1000.0, pc.sg)
        fluid.setMixingRule("classic")
        return fluid

    def k_values(self, stream: Stream) -> dict[str, float]:
        """Equilibrium ratios from the flashed fluid, keyed by slate name."""
        fluid, names = self._flashed(stream)
        phase = fluid.getPhase(0)
        return {name: float(phase.getComponent(j).getK())
                for j, name in enumerate(names)}


def _mw(component: str) -> float:
    pc = lookup_pseudo_component(component)
    if pc is not None:
        return pc.mw
    return component_data(component)["mw"]


def _mass_fractions(mol: dict[str, float]) -> dict[str, float]:
    masses = {c: x * _mw(c) for c, x in mol.items() if x > 0.0}
    total = sum(masses.values())
    if total <= 0.0:
        return {}
    return {c: m / total for c, m in masses.items()}


def _mixture_mw(mol: dict[str, float]) -> float:
    return sum(x * _mw(c) for c, x in mol.items())
