"""Column solver contracts shared by every rigorous-column implementation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from ..core.stream import Stream


@dataclass(frozen=True)
class SideDrawSpec:
    """One side draw: a product stream taken from a stage."""

    name: str
    stage: int                    # 1-based stage index
    molar_flow_mol_s: float | None = None  # None: the column spec fixes it
    vapor: bool = False

    def __post_init__(self) -> None:
        if self.stage < 1:
            raise ValueError("stage indices are 1-based")
        if self.molar_flow_mol_s is not None and self.molar_flow_mol_s <= 0.0:
            raise ValueError("side draw molar flow must be positive when set")


@dataclass(frozen=True)
class ColumnSpec:
    """Configuration of a rigorous distillation column.

    Stage numbering is 1-based from the condenser (stage 1) to the reboiler
    (stage ``stages``). ``condenser_spec`` and ``reboiler_spec`` are
    ``(type, value, units)`` triples such as ``("Reflux Ratio", 1.5, "")`` or
    ``("Product Molar Flow Rate", 60.0, "mol/s")``.
    """

    stages: int
    feed_stage: int
    top_pressure_kPa: float
    column_pressure_drop_kPa: float = 0.0
    condenser_spec: tuple[str, float, str] = ("Reflux Ratio", 1.5, "")
    reboiler_spec: tuple[str, float, str] = ("Product Molar Flow Rate", 60.0, "mol/s")
    side_draws: tuple[SideDrawSpec, ...] = ()
    pumparound_stages: tuple[int, ...] = ()
    condenser_type: str = "total"    # "total" | "partial"
    tolerance: float = 1e-6
    max_iterations: int = 200

    def __post_init__(self) -> None:
        if self.stages < 3:
            raise ValueError("a column needs at least 3 stages")
        if not 1 <= self.feed_stage <= self.stages:
            raise ValueError("feed_stage outside the column")
        if self.top_pressure_kPa <= 0.0:
            raise ValueError("top pressure must be positive")
        if self.column_pressure_drop_kPa < 0.0:
            raise ValueError("pressure drop cannot be negative")
        if self.tolerance <= 0.0 or self.max_iterations < 1:
            raise ValueError("invalid convergence parameters")
        for d in self.side_draws:
            if d.stage >= self.stages:
                raise ValueError(f"side draw {d.name!r} on the reboiler stage")
        if len({d.name for d in self.side_draws}) != len(self.side_draws):
            raise ValueError("duplicate side draw names")

    def stage_pressure_kPa(self, stage: int) -> float:
        """Linear pressure profile from the top to the bottom of the column."""
        if not 1 <= stage <= self.stages:
            raise ValueError("stage outside the column")
        if self.stages == 1:
            return self.top_pressure_kPa
        return self.top_pressure_kPa + self.column_pressure_drop_kPa * (stage - 1) / (self.stages - 1)


@dataclass(frozen=True)
class ColumnResult:
    """Converged (or best-attempt) column state."""

    converged: bool
    iterations: int
    residual: float
    temperatures_K: tuple[float, ...]      # per stage, 1..stages
    vapor_flows_mol_s: tuple[float, ...]   # per stage
    liquid_flows_mol_s: tuple[float, ...]
    compositions: tuple[dict[str, float], ...]  # liquid mole fractions per stage
    products: dict[str, Stream] = field(default_factory=dict)
    condenser_duty_kW: float = 0.0
    reboiler_duty_kW: float = 0.0
    notes: str = ""

    def __post_init__(self) -> None:
        n = len(self.temperatures_K)
        if not (len(self.vapor_flows_mol_s) == len(self.liquid_flows_mol_s)
                == len(self.compositions) == n):
            raise ValueError("per-stage result arrays must have equal length")


@runtime_checkable
class ColumnSolver(Protocol):
    """A rigorous column solver (Inside-Out or a fallback)."""

    name: str

    def solve(self, feed: Stream, spec: ColumnSpec, provider) -> ColumnResult:
        """Solve the MESH equations for ``feed`` and ``spec``.

        ``provider`` is a ``desalter.thermo.ThermoProvider``. Implementations
        must be deterministic: fixed iteration limits, no wall-clock
        termination, identical output for identical input.
        """
        ...
