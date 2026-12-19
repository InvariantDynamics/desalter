"""Recorded DWSIM 11 rigorous-column fixture: structure and internal consistency."""
from pathlib import Path

import pytest

from desalter.oracle.models import OracleColumnCase

FIXTURE = Path(__file__).resolve().parent.parent / "oracle/fixtures/column_dwsim11.json"


@pytest.fixture(scope="module")
def case() -> OracleColumnCase:
    return OracleColumnCase.model_validate_json(FIXTURE.read_text())


def test_column_fixture_is_recorded_not_interim(case):
    assert case.provenance.interim is False
    assert "dwsim 11" in case.provenance.generator
    assert case.column.side_draws  # this fixture exists for the side-draw path
    assert len(case.expected.products) == 2 + len(case.column.side_draws)


def test_column_fixture_molar_closure(case):
    total_in = sum(case.feed.components_mol_s.values())
    total_out = sum(p.molar_flow_mol_s for p in case.expected.products)
    assert total_out == pytest.approx(total_in, rel=1e-3)


def test_column_products_are_physically_ordered(case):
    by_role = {}
    for p in case.expected.products:
        by_role.setdefault(p.role, []).append(p)
    top = by_role["distillate"][0]
    bottoms = by_role["bottoms"][0]
    sides = sorted(by_role["side draw"], key=lambda p: p.stage)
    assert top.T_K < sides[0].T_K < sides[-1].T_K < bottoms.T_K
    # Lighter product leaves higher up the column with lower mass flow.
    assert top.mass_flow_kg_s < bottoms.mass_flow_kg_s
    for p in case.expected.products:
        assert p.T_K > 0.0
        assert p.mass_flow_kg_s / max(p.molar_flow_mol_s, 1e-9) > 0.05  # kg/mol sanity


def test_column_duties_positive(case):
    assert case.expected.condenser_duty_kW > 0.0
    assert case.expected.reboiler_duty_kW > 0.0
    # Reboiler supplies at least the condenser duty in this configuration.
    assert case.expected.reboiler_duty_kW > case.expected.condenser_duty_kW
