"""DWSIM oracle fixture models for the rigorous CDU/VDU track.

Fixtures are typed contracts between an external reference simulator (DWSIM,
or the documented shortcut-CDU formula as the interim generator) and
Desalter's comparison harness. The JSON Schema is generated with the other
contracts: ``make contracts``.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIXTURE_SCHEMA_ID = "desalter.oracle/cdu-case@1"


class OraclePseudoComponent(BaseModel):
    """One characterized feed cut, self-contained for regeneration."""

    model_config = ConfigDict(extra="forbid")

    name: str
    tb_k: float = Field(gt=0.0)
    sg: float = Field(gt=0.0)
    mw: float = Field(gt=0.0)
    mass_fraction: float = Field(gt=0.0, le=1.0)


class OracleFeed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_kg_s: float = Field(gt=0.0)
    T_K: float = Field(gt=0.0)
    P_kPa: float = Field(gt=0.0)
    components: list[OraclePseudoComponent] = Field(min_length=2)

    @model_validator(mode="after")
    def _fractions_sum_to_one(self) -> "OracleFeed":
        total = sum(c.mass_fraction for c in self.components)
        if abs(total - 1.0) > 1e-3:
            raise ValueError(f"feed mass fractions must sum to 1, got {total}")
        return self


class OracleConditions(BaseModel):
    """Column operating window: furnace flash conditions and TBP cut points.

    Products are ordered light to heavy; product i occupies the window
    [cut_points_K[i-1], cut_points_K[i]) with open ends.
    """

    model_config = ConfigDict(extra="forbid")

    furnace_T_K: float = Field(gt=0.0)
    furnace_P_kPa: float = Field(gt=0.0)
    products: list[str] = Field(min_length=2)
    cut_points_K: list[float] = Field(min_length=1)
    cut_overlap_sigma_K: float = Field(default=10.0, gt=0.0)

    @model_validator(mode="after")
    def _cuts_match_products(self) -> "OracleConditions":
        if len(self.cut_points_K) != len(self.products) - 1:
            raise ValueError("cut_points_K must have one fewer entries than products")
        if any(b <= a for a, b in zip(self.cut_points_K, self.cut_points_K[1:])):
            raise ValueError("cut_points_K must be strictly increasing")
        return self


class OracleProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_kg_s: float = Field(ge=0.0)
    tbp50_K: float | None = Field(default=None, gt=0.0)


class OracleExpected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    products: dict[str, OracleProduct]
    furnace_duty_kW: float | None = None
    flash_vapor_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    vdu_vapor_fraction: float | None = Field(default=None, ge=0.0, le=1.0)


class OracleTolerances(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_rel: float = Field(default=0.05, gt=0.0, le=1.0)
    tbp50_K: float = Field(default=15.0, gt=0.0)
    duty_rel: float = Field(default=0.10, gt=0.0, le=1.0)
    vapor_fraction_abs: float = Field(default=0.05, gt=0.0, le=1.0)


class OracleProvenance(BaseModel):
    """Who generated the expected values and how."""

    model_config = ConfigDict(extra="forbid")

    generator: str
    generated_at: str
    source: str
    interim: bool = True
    notes: str = ""


class CduOracleCase(BaseModel):
    """One CDU oracle case: feed, conditions, expected products, tolerances."""

    model_config = ConfigDict(extra="forbid")

    schema_id: Literal[FIXTURE_SCHEMA_ID] = FIXTURE_SCHEMA_ID
    case_id: str
    provenance: OracleProvenance
    feed: OracleFeed
    conditions: OracleConditions
    expected: OracleExpected
    tolerances: OracleTolerances = Field(default_factory=OracleTolerances)


ORACLE_SCHEMA_MODELS: tuple[type[BaseModel], ...] = (CduOracleCase,)
