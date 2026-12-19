"""Scenario configuration models (SPEC §2 scenarios/loader.py).

Loads YAML scenario files into a validated ``ScenarioConfig`` covering:
duration_s, dt, sample_every, crude feed, unit params, topology,
control_loops, and the fault schedule.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator

from ..faults.library import FAULT_TYPES, Fault


class FeedConfig(BaseModel):
    """Crude feed definition."""
    flow: float = Field(default=200.0, gt=0, description="kg/s")
    T: float = Field(default=300.0, gt=0, description="K")
    P: float = Field(default=500.0, gt=0, description="kPa")
    comp: dict[str, float] = Field(default_factory=dict)

    @field_validator("comp")
    @classmethod
    def _comp_sums_to_one(cls, v: dict[str, float]) -> dict[str, float]:
        if v and abs(sum(v.values()) - 1.0) > 0.01:
            raise ValueError(f"feed composition must sum to 1, got {sum(v.values())}")
        return v


class ControlLoopConfig(BaseModel):
    """One PID control loop binding a controller to a unit measurement."""
    name: str
    unit: str
    measurement: str          # sensor tag-suffix, e.g. "REACTOR.T.01"
    actuator: str             # actuator tag-suffix, e.g. "FEED.V.01"
    setpoint: float
    kp: float = 1.0
    ki: float = 0.0
    kd: float = 0.0
    output_limits: tuple[float, float] = (0.0, 100.0)


class FaultConfig(BaseModel):
    """One scheduled fault (converted to a faults.library.Fault)."""
    id: str
    fault_type: str
    unit: str
    start: float = Field(ge=0)
    end: float | None = None
    severity: float = Field(default=1.0, ge=0.0, le=1.0)
    description: str = ""
    labels: dict[str, Any] = Field(default_factory=dict)

    @field_validator("fault_type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in FAULT_TYPES:
            raise ValueError(
                f"unknown fault_type {v!r}; known: {sorted(FAULT_TYPES)}")
        return v

    def to_fault(self) -> Fault:
        cls = FAULT_TYPES[self.fault_type]
        return cls(
            id=self.id, unit=self.unit, start=self.start, end=self.end,
            severity=self.severity, description=self.description,
            labels=dict(self.labels),
        )


class ScenarioConfig(BaseModel):
    """Full scenario specification consumed by core.engine.Simulation."""
    name: str = "scenario"
    duration_s: float = Field(default=3600.0, gt=0)
    dt: float = Field(default=1.0, gt=0)
    sample_every: int = Field(default=60, ge=1)
    seed: int = 42
    out_dir: str = "runs/out"
    feed: FeedConfig = Field(default_factory=FeedConfig)
    extra_feeds: dict[str, FeedConfig] = Field(default_factory=dict)
    units: dict[str, dict[str, Any]] = Field(default_factory=dict)
    topology: list[tuple[str, str, str, str]] = Field(default_factory=list)
    control_loops: list[ControlLoopConfig] = Field(default_factory=list)
    faults: list[FaultConfig] = Field(default_factory=list)
    solver: dict[str, Any] = Field(default_factory=dict)

    def build_faults(self) -> list[Fault]:
        return [f.to_fault() for f in self.faults]


def load_scenario(path: str | Path) -> ScenarioConfig:
    """Load a YAML scenario file into a validated ScenarioConfig."""
    path = Path(path)
    with path.open() as fh:
        data = yaml.safe_load(fh) or {}
    cfg = ScenarioConfig.model_validate(data)
    if not cfg.name or cfg.name == "scenario":
        cfg = cfg.model_copy(update={"name": path.stem})
    return cfg


def run_scenario(
    path: str | Path,
    out_dir: str | Path | None = None,
    duration: float | None = None,
    dt: float | None = None,
) -> "Any":
    """Load a scenario YAML, run the Simulation, and return the RunResult."""
    from ..core.engine import RunResult, Simulation

    config = load_scenario(path)
    updates: dict[str, Any] = {}
    if out_dir is not None:
        updates["out_dir"] = str(out_dir)
    if duration is not None:
        updates["duration_s"] = float(duration)
    if dt is not None:
        updates["dt"] = float(dt)
    if updates:
        config = config.model_copy(update=updates)
    return Simulation(config).run()
