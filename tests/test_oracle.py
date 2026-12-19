"""Oracle harness: fixture contract, comparison logic, and lumped baseline."""
import json
from pathlib import Path

import pytest

from desalter.oracle import (CduOracleCase, ProductResult, compare,
                             run_lumped_cdu)

FIXTURE = Path(__file__).resolve().parent.parent / "oracle/fixtures/cdu_basecase_v1.json"


@pytest.fixture(scope="module")
def case() -> CduOracleCase:
    return CduOracleCase.model_validate_json(FIXTURE.read_text())


def test_fixture_parses_and_is_well_formed(case):
    assert case.case_id == "cdu_basecase_v1"
    assert case.provenance.interim  # replaced by a recorded DWSIM run later
    names = list(case.expected.products)
    assert names == case.conditions.products
    total = sum(p.flow_kg_s for p in case.expected.products.values())
    assert total == pytest.approx(case.feed.flow_kg_s, rel=1e-3)
    assert len(case.feed.components) == 30


def test_self_consistency_passes(case):
    actual = {name: ProductResult(flow_kg_s=p.flow_kg_s, tbp50_K=p.tbp50_K)
              for name, p in case.expected.products.items()}
    report = compare(case, actual, actual_duty_kW=case.expected.furnace_duty_kW)
    assert report.passed
    assert report.max_flow_rel_err == pytest.approx(0.0)


def test_perturbation_fails_with_named_deviation(case):
    actual = {name: ProductResult(flow_kg_s=p.flow_kg_s, tbp50_K=p.tbp50_K)
              for name, p in case.expected.products.items()}
    expected_diesel = case.expected.products["diesel"].flow_kg_s
    actual["diesel"] = ProductResult(flow_kg_s=expected_diesel * 1.5,
                                     tbp50_K=case.expected.products["diesel"].tbp50_K)
    report = compare(case, actual)
    assert not report.passed
    diesel = [d for d in report.deviations if d.product == "diesel" and d.field == "flow_kg_s"]
    assert diesel and not diesel[0].within_tolerance
    assert diesel[0].error == pytest.approx(0.5)
    assert "diesel" in report.summary()


def test_missing_product_fails(case):
    report = compare(case, {"naphtha": ProductResult(flow_kg_s=1.0)})
    assert not report.passed


def test_lumped_baseline_runs_and_reports(case):
    actual, duty = run_lumped_cdu(case)
    assert set(actual) == set(case.conditions.products)
    assert sum(p.flow_kg_s for p in actual.values()) == pytest.approx(case.feed.flow_kg_s)
    assert duty > 0.0
    report = compare(case, actual, actual_duty_kW=duty)
    # The report is produced honestly either way; the lumped baseline is not
    # asserted to pass — closing that gap is the RigorousCDU work.
    assert report.deviations
    print("\n" + report.summary())


def test_fixture_matches_generated_schema():
    rendered = json.loads(FIXTURE.read_text())
    assert rendered["schema_id"] == "desalter.oracle/cdu-case@1"
