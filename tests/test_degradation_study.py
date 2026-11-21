import numpy as np
import pytest
from refinery_sim.lab.degradation_study import Profile,run_case,validate_run,Observation


def test_actual_multiplier_profile_units_and_bounds():
    p=Profile('fast-decay',100,200)
    assert p.multiplier(0)==1 and p.multiplier(100)==1 and p.multiplier(200)==4.5 and p.multiplier(300)==8
    for t in [0,100,200,300,1000]:assert 0<=(p.multiplier(t)-1)/20<=1


def test_confirmation_seeds_rejected_before_any_simulation(monkeypatch):
    import refinery_sim.lab.degradation_study as module
    monkeypatch.setattr(module,'LabRuntime',lambda *_:pytest.fail('simulator constructed before admission'))
    for seed in [1301,71001,60001,1001]:
        with pytest.raises(ValueError,match='sealed'):run_case(seed,'fast-decay')


def test_observer_has_no_schedule_or_latent_truth_and_does_not_resample():
    seen=[];a=run_case(42,'healthy',duration=120,mode='mechanism',observer=seen.append)
    b=run_case(42,'healthy',duration=120,mode='mechanism')
    assert len(seen)==3 and set(vars(seen[0]))=={'simulation_second','available_at_wall_ns','values'}
    np.testing.assert_array_equal([x.values for x in a['observations']],[x.values for x in b['observations']])
    assert a['metadata']['maximumOneStepEquationError']==0


def test_zero_dose_matches_healthy_with_fault_attached(monkeypatch):
    import refinery_sim.lab.degradation_study as module
    original=module.Profile
    monkeypatch.setattr(module,'Profile',lambda case,onset:original(case,60))
    a=run_case(42,'healthy',duration=180,mode='mechanism');b=run_case(42,'zero-dose',duration=180,mode='mechanism')
    np.testing.assert_array_equal([x.values for x in a['observations']],[x.values for x in b['observations']])
    np.testing.assert_array_equal(a['truth'],b['truth'])
