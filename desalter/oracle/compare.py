"""Oracle comparison harness: Desalter CDU results vs a fixture.

The harness is deliberately separate from any runner: anything that can
produce per-product flows (and optionally TBP50 and furnace duty) can be
compared against a fixture, with tolerances taken from the fixture itself.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import CduOracleCase


@dataclass(frozen=True)
class ProductResult:
    flow_kg_s: float
    tbp50_K: float | None = None


@dataclass(frozen=True)
class Deviation:
    product: str
    field: str
    expected: float
    actual: float
    error: float
    within_tolerance: bool


@dataclass(frozen=True)
class OracleReport:
    case_id: str
    passed: bool
    deviations: tuple[Deviation, ...]
    max_flow_rel_err: float

    def summary(self) -> str:
        lines = [f"oracle case {self.case_id}: {'PASS' if self.passed else 'FAIL'}"]
        for d in self.deviations:
            mark = "ok  " if d.within_tolerance else "FAIL"
            lines.append(f"  {mark} {d.product}.{d.field}: expected {d.expected:.4g}, "
                         f"actual {d.actual:.4g}, err {d.error:.4g}")
        return "\n".join(lines)


def compare(case: CduOracleCase, actual: dict[str, ProductResult],
            actual_duty_kW: float | None = None,
            actual_flash_vf: float | None = None,
            actual_vdu_vf: float | None = None) -> OracleReport:
    """Compare actual per-product results against the fixture's expectations."""
    deviations: list[Deviation] = []
    tol = case.tolerances
    for name, expected_product in case.expected.products.items():
        got = actual.get(name)
        if got is None:
            deviations.append(Deviation(name, "flow_kg_s", expected_product.flow_kg_s,
                                        0.0, float("inf"), False))
            continue
        if expected_product.flow_kg_s > 1e-9:
            rel = abs(got.flow_kg_s - expected_product.flow_kg_s) / expected_product.flow_kg_s
            deviations.append(Deviation(name, "flow_kg_s", expected_product.flow_kg_s,
                                        got.flow_kg_s, rel, rel <= tol.flow_rel))
        if expected_product.tbp50_K is not None and got.tbp50_K is not None:
            err = abs(got.tbp50_K - expected_product.tbp50_K)
            deviations.append(Deviation(name, "tbp50_K", expected_product.tbp50_K,
                                        got.tbp50_K, err, err <= tol.tbp50_K))
    if case.expected.furnace_duty_kW is not None and actual_duty_kW is not None:
        expected = case.expected.furnace_duty_kW
        rel = abs(actual_duty_kW - expected) / max(abs(expected), 1e-9)
        deviations.append(Deviation("cdu", "furnace_duty_kW", expected,
                                    actual_duty_kW, rel, rel <= tol.duty_rel))
    for field, expected, actual in (
        ("flash_vapor_fraction", case.expected.flash_vapor_fraction, actual_flash_vf),
        ("vdu_vapor_fraction", case.expected.vdu_vapor_fraction, actual_vdu_vf),
    ):
        if expected is not None and actual is not None:
            err = abs(actual - expected)
            deviations.append(Deviation("cdu", field, expected, actual, err,
                                        err <= tol.vapor_fraction_abs))

    flow_errs = [d.error for d in deviations
                 if d.field == "flow_kg_s" and d.error != float("inf")]
    return OracleReport(
        case_id=case.case_id,
        passed=bool(deviations) and all(d.within_tolerance for d in deviations),
        deviations=tuple(deviations),
        max_flow_rel_err=max(flow_errs, default=float("inf")),
    )
