"""Recorded DWSIM 11 fixture: provenance, product flows, and known gaps.

The DWSIM-recorded fixture anchors the flash-zone physics. Product flows and
TBP50 share the documented erf-window semantics, so the window-mode AssayCDU
matches them exactly by construction; the recorded duty and vapor fractions
are the physics targets and currently report deviations by design:

- implied duty (product sensible heat basis) excludes vaporization latent heat;
- the ideal provider over-volatilizes heavy material at flash conditions;
- the SRK provider lands between the ideal model and DWSIM's PR.

These deviations are asserted to be *reported*, not to pass; closing them is
tracked on the Phase 2C roadmap.
"""
from pathlib import Path

import pytest

from desalter.core.stream import Stream
from desalter.oracle import CduOracleCase, ProductResult, compare
from desalter.thermo import (IdealThermo, clear_registry, heater_duty_kw,
                             register_pseudo_components)
from desalter.thermo.assay import PseudoComponent
from desalter.thermo.energy import unit_energy
from desalter.units.assay_cdu import AssayCDU

FIXTURE = Path(__file__).resolve().parent.parent / "oracle/fixtures/cdu_basecase_dwsim11.json"


@pytest.fixture(autouse=True)
def clean_registry():
    clear_registry()
    yield
    clear_registry()


@pytest.fixture(scope="module")
def case() -> CduOracleCase:
    return CduOracleCase.model_validate_json(FIXTURE.read_text())


def run_assay_cdu(case, **params):
    register_pseudo_components([PseudoComponent(name=c.name, tb_k=c.tb_k, sg=c.sg,
                                                mw=c.mw, mass_fraction=c.mass_fraction)
                                for c in case.feed.components])
    feed = Stream(flow=case.feed.flow_kg_s, T=case.feed.T_K, P=case.feed.P_kPa,
                  comp={c.name: c.mass_fraction for c in case.feed.components})
    unit = AssayCDU("ACDU_ORACLE", {"seed": 0, "feed_valve": 100.0,
                                    "T_furnace_init": case.conditions.furnace_T_K,
                                    **params})
    unit.register_io({"feed": feed}, {p: Stream() for p in unit.PORTS})
    for i in range(600):
        unit.step(1.0, float(i))
    actual = {p: ProductResult(flow_kg_s=unit.outputs[p].flow,
                               tbp50_K=unit.outputs[p].T if unit.outputs[p].flow > 0 else None)
              for p in unit.PORTS}
    return unit, actual, feed


def test_fixture_is_recorded_not_interim(case):
    assert case.provenance.interim is False
    assert "dwsim 11" in case.provenance.generator
    assert case.expected.flash_vapor_fraction is not None
    assert case.expected.vdu_vapor_fraction is not None
    assert case.expected.furnace_duty_kW is not None


def test_windows_mode_matches_recorded_products(case):
    unit, actual, _ = run_assay_cdu(case)
    report = compare(case, actual)
    flow_devs = [d for d in report.deviations if d.field in ("flow_kg_s", "tbp50_K")]
    assert flow_devs
    assert all(d.within_tolerance for d in flow_devs)


def test_known_gaps_are_reported_not_hidden(case):
    unit, actual, _ = run_assay_cdu(case)
    report = compare(case, actual,
                     actual_duty_kW=unit_energy(unit, IdealThermo()).implied_duty,
                     actual_flash_vf=unit.vapor_fraction,
                     actual_vdu_vf=unit.vdu_recovery)
    fields = {d.field for d in report.deviations}
    assert {"furnace_duty_kW", "flash_vapor_fraction", "vdu_vapor_fraction"} <= fields
    # The recorded equilibrium state is currently beyond the ideal model.
    duty = next(d for d in report.deviations if d.field == "furnace_duty_kW")
    assert not duty.within_tolerance
    print("\n" + report.summary())


def test_equilibrium_duty_basis_matches_recorded_dwsim(case):
    """Furnace duty with the heat of vaporization agrees with DWSIM within 10%.

    This is the heater basis (feed -> furnace outlet), not the net unit implied
    duty: it includes latent heat and is what the DWSIM heater records.
    """
    _, _, feed = run_assay_cdu(case)
    recorded = case.expected.furnace_duty_kW
    assert recorded is not None
    duty = heater_duty_kw(feed, case.conditions.furnace_T_K, case.conditions.furnace_P_kPa,
                          IdealThermo())
    assert abs(duty - recorded) / recorded < 0.10


def test_neqsim_equilibrium_duty_basis_matches_recorded_dwsim(case):
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        provider = NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    _, _, feed = run_assay_cdu(case)
    recorded = case.expected.furnace_duty_kW
    duty = heater_duty_kw(feed, case.conditions.furnace_T_K, case.conditions.furnace_P_kPa,
                          provider)
    assert abs(duty - recorded) / recorded < 0.10


def test_neqsim_equilibrium_mode_reports_against_dwsim(case):
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    unit, actual, _ = run_assay_cdu(case, vdu_mode="equilibrium", provider="neqsim")
    from desalter.thermo.neqsim import NeqSimThermo
    report = compare(case, actual,
                     actual_duty_kW=unit_energy(unit, NeqSimThermo()).implied_duty,
                     actual_flash_vf=unit.vapor_fraction,
                     actual_vdu_vf=unit.vdu_recovery)
    assert report.deviations
    vdu = next(d for d in report.deviations if d.field == "vdu_vapor_fraction")
    assert vdu.expected == pytest.approx(case.expected.vdu_vapor_fraction)
    print("\n" + report.summary())
