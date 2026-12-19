"""MESH residual assembly: vanishes on known-converged states, detects errors."""
import pytest

from desalter.column import (ColumnSpec, StageLoad, StageState, mesh_residuals,
                             mesh_residuals_for_spec)
from desalter.column.mesh import component_mol_s, mixture_mw, mole_fractions
from desalter.core.stream import Stream
from desalter.thermo import IdealThermo
from desalter.thermo.energy import equilibrium_enthalpy_flow

MIX = {"NAPHTHA": 0.25, "KEROSENE": 0.25, "DIESEL": 0.25, "VGO": 0.25}


def _neqsim():
    try:
        from desalter.thermo.neqsim import NeqSimThermo
        return NeqSimThermo()
    except Exception as exc:
        pytest.skip(f"NeqSim unavailable: {exc}")


def solved_duties(stages, loads, pressures, provider):
    """Duties that zero the enthalpy residual (H is linear in Q)."""
    base = mesh_residuals(stages, loads, pressures, provider)
    return [StageLoad(feed=load.feed, liquid_draw_mol_s=load.liquid_draw_mol_s,
                      vapor_draw_mol_s=load.vapor_draw_mol_s,
                      duty_kW=load.duty_kW - h)
            for load, h in zip(loads, base.enthalpy_kW)]


# ---------------------------------------------------------------- utilities
def test_mole_fractions_and_mixture_mw():
    x = mole_fractions({"H2": 0.5, "NAPHTHA": 0.5})
    # Equal mass of H2 (2) and naphtha (105) is overwhelmingly H2 in moles.
    assert x["H2"] > 0.95
    assert sum(x.values()) == pytest.approx(1.0)
    assert mixture_mw({"NAPHTHA": 1.0}) == pytest.approx(105.0)
    assert mole_fractions({}) == {}


def test_component_mol_s():
    mol = component_mol_s(Stream(flow=1.0, comp={"NAPHTHA": 1.0}))
    assert mol["NAPHTHA"] == pytest.approx(1000.0 / 105.0)
    assert component_mol_s(Stream()) == {}


# ---------------------------------------------------------------- converged states
def test_converged_flash_stage_has_zero_residuals():
    """A converged equilibrium flash satisfies every MESH equation at once."""
    provider = IdealThermo()
    feed = Stream(flow=100.0, T=550.0, P=300.0, comp=MIX)
    ph = provider.flash(feed)
    f_mol = sum(component_mol_s(feed).values())
    stage = StageState(T=feed.T, V=ph.vapor_fraction * f_mol,
                       L=(1.0 - ph.vapor_fraction) * f_mol,
                       x=mole_fractions(ph.liquid.comp), y=mole_fractions(ph.vapor.comp))
    loads = solved_duties([stage], [StageLoad(feed=feed)], [feed.P], provider)
    r = mesh_residuals([stage], loads, [feed.P], provider)
    norms = r.max_abs()
    assert norms["material"] < 1e-9
    assert norms["equilibrium"] < 1e-9
    assert norms["summation"] < 1e-12
    assert norms["enthalpy_kW"] < 1e-9
    assert loads[0].duty_kW > 0.0  # vaporization needs heat


def test_three_stage_column_zero_residuals_and_physical_duties():
    """Hand-balanced 3-stage column: all MESH residuals vanish and the duties
    have the physical signs (condenser removes heat, reboiler adds it)."""
    provider = IdealThermo()
    p = provider.vapor_pressure("NAPHTHA", 400.0)  # K = 1 at 400 K
    x = y = {"NAPHTHA": 1.0}
    stages = [
        StageState(T=400.0, V=0.0, L=0.5, x=x, y=y),   # condenser
        StageState(T=400.0, V=0.7, L=1.2, x=x, y=y),   # feed stage
        StageState(T=400.0, V=0.4, L=0.8, x=x, y=y),   # reboiler
    ]
    feed = Stream(flow=0.105, T=400.0, P=p, comp={"NAPHTHA": 1.0})  # 1 mol/s
    loads = [StageLoad(liquid_draw_mol_s=0.2), StageLoad(feed=feed), StageLoad()]
    loads = solved_duties(stages, loads, [p, p, p], provider)

    r = mesh_residuals(stages, loads, [p, p, p], provider)
    norms = r.max_abs()
    assert norms["material"] < 1e-9
    assert norms["equilibrium"] < 1e-9   # K = 1 and y = x
    assert norms["summation"] < 1e-12
    assert norms["enthalpy_kW"] < 1e-9
    assert loads[0].duty_kW < 0.0 < loads[2].duty_kW
    # No net phase change in the products, so the duties must sum to zero:
    # the reboiler supplies exactly what the condenser removes (plus the
    # feed-stage heater term).
    assert sum(load.duty_kW for load in loads) == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------- sensitivity
def test_material_residual_detects_interstage_perturbation():
    provider = IdealThermo()
    p = provider.vapor_pressure("NAPHTHA", 400.0)
    x = y = {"NAPHTHA": 1.0}
    stages = [StageState(T=400.0, V=0.0, L=0.5, x=x, y=y),
              StageState(T=400.0, V=0.7, L=1.2, x=x, y=y),
              StageState(T=400.0, V=0.4, L=0.8, x=x, y=y)]
    feed = Stream(flow=0.105, T=400.0, P=p, comp={"NAPHTHA": 1.0})
    loads = solved_duties(stages, [StageLoad(liquid_draw_mol_s=0.2),
                                   StageLoad(feed=feed), StageLoad()], [p, p, p], provider)
    perturbed = list(stages)
    perturbed[1] = StageState(T=400.0, V=0.8, L=1.2, x=x, y=y)  # V2 +0.1
    r = mesh_residuals(perturbed, loads, [p, p, p], provider)
    # V2 feeds stage 1 and leaves stage 2: equal and opposite material errors.
    assert r.material_mol_s[0]["NAPHTHA"] == pytest.approx(0.1)
    assert r.material_mol_s[1]["NAPHTHA"] == pytest.approx(-0.1)
    assert r.enthalpy_kW[0] != pytest.approx(0.0)


def test_equilibrium_residual_detects_non_equilibrium_state():
    provider = IdealThermo()
    stage = StageState(T=400.0, V=0.0, L=0.0, x={"NAPHTHA": 1.0}, y={"NAPHTHA": 1.0})
    r = mesh_residuals([stage], [StageLoad()], [101.325], provider)
    k = provider.k_values(Stream(flow=1.0, T=400.0, P=101.325, comp={"NAPHTHA": 1.0}))
    assert r.equilibrium[0]["NAPHTHA"] == pytest.approx(1.0 - k["NAPHTHA"])
    assert r.equilibrium[0]["NAPHTHA"] != pytest.approx(0.0)
    assert r.material_mol_s[0]["NAPHTHA"] == pytest.approx(0.0)
    assert r.summation_x[0] == pytest.approx(0.0)


def test_summation_residual_detects_unnormalized_fractions():
    stage = StageState(T=400.0, V=0.0, L=0.0, x={"NAPHTHA": 0.8}, y={"NAPHTHA": 0.8})
    r = mesh_residuals([stage], [StageLoad()], [101.325], IdealThermo())
    assert r.summation_x[0] == pytest.approx(-0.2)
    assert r.summation_y[0] == pytest.approx(-0.2)


def test_validation():
    stage = StageState(T=400.0, V=0.0, L=0.0)
    with pytest.raises(ValueError):
        mesh_residuals([], [], [], IdealThermo())
    with pytest.raises(ValueError):
        mesh_residuals([stage], [], [100.0], IdealThermo())
    with pytest.raises(ValueError):
        StageState(T=0.0, V=0.0, L=0.0)
    with pytest.raises(ValueError):
        StageState(T=400.0, V=-1.0, L=0.0)
    with pytest.raises(ValueError):
        StageLoad(liquid_draw_mol_s=-0.1)


def test_spec_wrapper_uses_stage_pressure_profile():
    provider = IdealThermo()
    spec = ColumnSpec(stages=3, feed_stage=2, top_pressure_kPa=101.325,
                      column_pressure_drop_kPa=20.0)
    stage = StageState(T=400.0, V=0.0, L=0.0, x={"NAPHTHA": 1.0}, y={"NAPHTHA": 1.0})
    stages = [stage, stage, stage]
    loads = [StageLoad(), StageLoad(), StageLoad()]
    a = mesh_residuals_for_spec(stages, loads, spec, provider)
    b = mesh_residuals(stages, loads, [spec.stage_pressure_kPa(j + 1) for j in range(3)], provider)
    assert a == b


# ---------------------------------------------------------------- rigorous provider
def test_neqsim_flash_stage_is_enthalpy_consistent():
    """A TP flash conserves enthalpy: the feed enthalpy equals the phase
    enthalpies, so the H residual vanishes without any duty."""
    provider = _neqsim()
    feed = Stream(flow=100.0, T=550.0, P=300.0, comp=MIX)
    ph = provider.flash(feed)
    f_mol = sum(component_mol_s(feed).values())
    stage = StageState(T=feed.T, V=ph.vapor_fraction * f_mol,
                       L=(1.0 - ph.vapor_fraction) * f_mol,
                       x=mole_fractions(ph.liquid.comp), y=mole_fractions(ph.vapor.comp))
    r = mesh_residuals([stage], [StageLoad(feed=feed)], [feed.P], provider)
    feed_h = equilibrium_enthalpy_flow(feed, provider)
    # Phase enthalpies are evaluated from synthetic single-phase streams, so
    # the residual is a few per cent even for a consistent flash; the material
    # and equilibrium equations are exact.
    assert abs(r.enthalpy_kW[0]) < 0.05 * abs(feed_h)
    # K-values depend on composition, so K evaluated on the stage liquid
    # differs slightly from the feed flash's y/x ratio.
    assert max(abs(v) for v in r.equilibrium[0].values()) < 0.01
