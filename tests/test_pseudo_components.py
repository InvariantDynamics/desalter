"""Assay-driven pseudo-component generation, registry, and provider integration."""
import pytest

from desalter.core.stream import Stream
from desalter.thermo import (CrudeAssay, DistillationPoint, IdealThermo,
                             clear_registry, generate_pseudo_components,
                             lookup_pseudo_component, mean_molecular_weight,
                             register_pseudo_components,
                             specific_gravity_from_watson_k, watson_k)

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


@pytest.fixture(autouse=True)
def clean_registry():
    clear_registry()
    yield
    clear_registry()


def make_assay(**overrides) -> CrudeAssay:
    data = {"name": "test-crude", "api_gravity": 32.0, "sulfur_wt_pct": 0.5, "tbp": TBP}
    data.update(overrides)
    return CrudeAssay(**data)


def test_watson_k_round_trip_and_plausibility():
    assay = make_assay()
    k = watson_k(assay.temperature_at(50.0), assay.specific_gravity)
    assert 11.0 < k < 13.0  # typical crude range
    assert specific_gravity_from_watson_k(assay.temperature_at(50.0), k) == \
        pytest.approx(assay.specific_gravity)


def test_watson_k_rejects_nonpositive_inputs():
    with pytest.raises(ValueError):
        watson_k(0.0, 0.8)
    with pytest.raises(ValueError):
        specific_gravity_from_watson_k(500.0, 0.0)


def test_generate_pseudo_components_structure():
    pcs = generate_pseudo_components(make_assay(), n_cuts=30)
    assert len(pcs) == 30
    assert sum(pc.mass_fraction for pc in pcs) == pytest.approx(1.0)
    tbs = [pc.tb_k for pc in pcs]
    sgs = [pc.sg for pc in pcs]
    mws = [pc.mw for pc in pcs]
    assert all(b > a for a, b in zip(tbs, tbs[1:]))
    assert all(b > a for a, b in zip(sgs, sgs[1:]))  # constant Watson K -> heavier cut, higher SG
    assert all(b > a for a, b in zip(mws, mws[1:]))  # Riazi-Daubert is monotonic here
    assert len({pc.name for pc in pcs}) == len(pcs)


def test_generate_anchors_gravity_at_t50():
    assay = make_assay()
    pcs = generate_pseudo_components(assay, n_cuts=20)
    t50 = assay.temperature_at(50.0)
    anchored = min(pcs, key=lambda pc: abs(pc.tb_k - t50))
    assert abs(anchored.sg - assay.specific_gravity) < 0.01


def test_generated_mw_is_plausible_in_diesel_range():
    pcs = generate_pseudo_components(make_assay(), n_cuts=30)
    diesel_cut = min(pcs, key=lambda pc: abs(pc.tb_k - 580.0))
    assert 180.0 < diesel_cut.mw < 280.0


def test_generate_validates_cut_count():
    with pytest.raises(ValueError):
        generate_pseudo_components(make_assay(), n_cuts=1)
    with pytest.raises(ValueError):
        generate_pseudo_components(make_assay(), n_cuts=201)


def test_registry_round_trip_and_conflict_guard():
    pcs = generate_pseudo_components(make_assay(), n_cuts=5)
    register_pseudo_components(pcs)
    assert lookup_pseudo_component(pcs[0].name) == pcs[0]
    assert lookup_pseudo_component("UNKNOWN") is None
    register_pseudo_components(pcs)  # idempotent
    conflicting = [pcs[0].__class__(name=pcs[0].name, tb_k=pcs[0].tb_k + 1.0,
                                    sg=pcs[0].sg, mw=pcs[0].mw,
                                    mass_fraction=pcs[0].mass_fraction)]
    with pytest.raises(ValueError):
        register_pseudo_components(conflicting)


def test_ideal_provider_uses_registered_properties():
    pcs = generate_pseudo_components(make_assay(), n_cuts=10)
    register_pseudo_components(pcs)
    light, mid, heavy = pcs[1], pcs[4], pcs[8]
    s = Stream(flow=100.0, T=600.0, P=150.0,
               comp={light.name: 0.4, mid.name: 0.3, heavy.name: 0.3})
    thermo = IdealThermo()
    k = thermo.k_values(s)
    assert k[light.name] > k[mid.name] > k[heavy.name]
    ph = thermo.flash(s)
    assert ph.vapor.flow + ph.liquid.flow == pytest.approx(s.flow)


def test_ideal_provider_anchored_at_registered_boiling_point():
    pcs = generate_pseudo_components(make_assay(), n_cuts=5)
    register_pseudo_components(pcs)
    assert IdealThermo().vapor_pressure(pcs[2].name, pcs[2].tb_k) == pytest.approx(101.325)


def test_neqsim_fluid_from_assay_builds_and_flashes():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        provider = NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    assay = make_assay()
    fluid = provider.fluid_from_assay(assay, T=600.0, P=150.0, n_cuts=12)
    ops = provider._j.thermodynamicoperations.ThermodynamicOperations(fluid)
    ops.TPflash()
    fluid.initProperties()
    # Furnace-outlet conditions on a mid crude: gas and oil must coexist.
    assert fluid.getNumberOfPhases() == 2
    # Registered for Stream-based flashes downstream.
    pcs = generate_pseudo_components(assay, n_cuts=12)
    assert lookup_pseudo_component(pcs[0].name) == pcs[0]


def test_neqsim_stream_flash_resolves_registered_cuts():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        provider = NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")
    pcs = generate_pseudo_components(make_assay(), n_cuts=6)
    register_pseudo_components(pcs)
    s = Stream(flow=50.0, T=550.0, P=300.0,
               comp={pc.name: pc.mass_fraction for pc in pcs})
    ph = provider.flash(s)
    assert ph.vapor.flow + ph.liquid.flow == pytest.approx(s.flow)
    assert ph.two_phase
    k = provider.k_values(s)
    assert k[pcs[0].name] > k[pcs[-1].name]
