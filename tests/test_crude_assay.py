"""Crude assay model: validation, TBP interpolation, and slate characterization."""
import pytest
from pydantic import ValidationError

from refinery_sim.thermo import (CRUDE_SLATE, CrudeAssay, DistillationPoint,
                                 characterize, default_cut_points,
                                 mean_molecular_weight, specific_gravity)

TBP = [
    DistillationPoint(temperature_k=300.0, cumulative_mass_pct=0.0),
    DistillationPoint(temperature_k=400.0, cumulative_mass_pct=15.0),
    DistillationPoint(temperature_k=500.0, cumulative_mass_pct=32.0),
    DistillationPoint(temperature_k=600.0, cumulative_mass_pct=48.0),
    DistillationPoint(temperature_k=700.0, cumulative_mass_pct=64.0),
    DistillationPoint(temperature_k=800.0, cumulative_mass_pct=78.0),
    DistillationPoint(temperature_k=900.0, cumulative_mass_pct=90.0),
    DistillationPoint(temperature_k=1000.0, cumulative_mass_pct=100.0),
]


def make_assay(**overrides) -> CrudeAssay:
    data = {"name": "test-crude", "api_gravity": 32.0, "sulfur_wt_pct": 0.5, "tbp": TBP}
    data.update(overrides)
    return CrudeAssay(**data)


def test_specific_gravity():
    assert specific_gravity(10.0) == pytest.approx(1.0)
    assert specific_gravity(32.0) == pytest.approx(141.5 / 163.5)


def test_tbp_must_be_monotonic_in_temperature():
    with pytest.raises(ValidationError):
        make_assay(tbp=[DistillationPoint(temperature_k=500.0, cumulative_mass_pct=10.0),
                        DistillationPoint(temperature_k=400.0, cumulative_mass_pct=20.0)])


def test_tbp_must_be_monotonic_in_mass():
    with pytest.raises(ValidationError):
        make_assay(tbp=[DistillationPoint(temperature_k=400.0, cumulative_mass_pct=20.0),
                        DistillationPoint(temperature_k=500.0, cumulative_mass_pct=10.0)])


def test_tbp_needs_two_points_and_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        make_assay(tbp=[DistillationPoint(temperature_k=400.0, cumulative_mass_pct=20.0)])
    with pytest.raises(ValidationError):
        make_assay(unsupported_field=1.0)


def test_temperature_at_interpolates_and_clamps():
    assay = make_assay()
    assert assay.temperature_at(32.0) == pytest.approx(500.0)
    assert assay.temperature_at(23.5) == pytest.approx(450.0)
    assert assay.temperature_at(0.0) == pytest.approx(300.0)
    assert assay.temperature_at(100.0) == pytest.approx(1000.0)


def test_mass_at_interpolates_and_clamps():
    assay = make_assay()
    assert assay.mass_at(500.0) == pytest.approx(32.0)
    assert assay.mass_at(450.0) == pytest.approx(23.5)
    assert assay.mass_at(100.0) == pytest.approx(0.0)
    assert assay.mass_at(1200.0) == pytest.approx(100.0)


def test_mean_molecular_weight_is_plausible_and_monotonic():
    mw = mean_molecular_weight(550.0, 0.87)
    assert 150.0 < mw < 300.0
    assert mean_molecular_weight(650.0, 0.87) > mw


def test_mean_mw_uses_fifty_percent_boiling_point():
    assay = make_assay()
    assert assay.mean_mw == pytest.approx(
        mean_molecular_weight(assay.temperature_at(50.0), assay.specific_gravity))


def test_default_cut_points_are_the_tb_midpoints():
    cuts = default_cut_points()
    assert len(cuts) == len(CRUDE_SLATE) - 1
    assert all(b > a for a, b in zip(cuts, cuts[1:]))


def test_characterize_maps_tbp_mass_between_cuts():
    split = characterize(make_assay())
    assert set(split.composition) == set(CRUDE_SLATE)
    assert sum(split.composition.values()) == pytest.approx(1.0)
    # Default cuts at 340/460/540/650/810 K against the TBP above.
    expected = {"LPG": 6.0, "NAPHTHA": 19.2, "KEROSENE": 13.2,
                "DIESEL": 17.6, "VGO": 23.2, "RESID": 20.8}
    for name, pct in expected.items():
        assert split.composition[name] == pytest.approx(pct / 100.0)
    assert split.cut_points_k == default_cut_points()


def test_heavier_assay_puts_more_mass_in_resid():
    light = characterize(make_assay())
    shifted = [DistillationPoint(temperature_k=p.temperature_k + 100.0,
                                 cumulative_mass_pct=p.cumulative_mass_pct) for p in TBP]
    heavy = characterize(make_assay(tbp=shifted))
    assert heavy.composition["RESID"] > light.composition["RESID"]


def test_h2s_is_carved_out_of_the_slate():
    split = characterize(make_assay(h2s_wt_pct=0.5))
    assert split.composition["H2S"] == pytest.approx(0.005)
    assert sum(split.composition.values()) == pytest.approx(1.0)
    assert sum(w for c, w in split.composition.items() if c != "H2S") == pytest.approx(0.995)


def test_split_builds_a_simulator_stream():
    split = characterize(make_assay())
    s = split.stream(flow=120.0, T=350.0, P=400.0)
    assert s.flow == 120.0
    assert s.T == 350.0
    assert s.P == 400.0
    assert s.comp == pytest.approx(split.composition)
    assert split.sulfur_wt_pct == 0.5


def test_characterize_validates_cut_points():
    assay = make_assay()
    with pytest.raises(ValueError):
        characterize(assay, cut_points_k=(400.0, 500.0))
    with pytest.raises(ValueError):
        characterize(assay, cut_points_k=(400.0, 300.0, 500.0, 600.0, 700.0))
