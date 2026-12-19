"""Column contracts and the Thomas tridiagonal kernel."""
import numpy as np
import pytest

from desalter.column import (ColumnResult, ColumnSolver, ColumnSpec,
                             SideDrawSpec, SingularTridiagonalError,
                             solve_tridiagonal)
from desalter.core.stream import Stream
from desalter.thermo import IdealThermo


# ---------------------------------------------------------------- tridiagonal
def dense_from(a, d, c, n):
    m = np.zeros((n, n))
    for i in range(n):
        m[i, i] = d[i]
        if i:
            m[i, i - 1] = a[i - 1]
        if i < n - 1:
            m[i, i + 1] = c[i]
    return m


def test_solves_known_system():
    # 2x - y = 5; -x + 3y = 9  ->  x = 4.8, y = 4.6
    a, d, c = [-1.0], [2.0, 3.0], [-1.0]
    x = solve_tridiagonal(a, d, c, [5.0, 9.0])
    assert x == pytest.approx([4.8, 4.6])


@pytest.mark.parametrize("n", [1, 2, 5, 40])
def test_matches_dense_solve(n):
    rng = np.random.default_rng(n)
    a = rng.normal(size=n - 1)
    c = rng.normal(size=n - 1)
    d = rng.normal(size=n) + 4.0 * np.max(np.abs(rng.normal(size=n)))  # diagonally dominant
    b = rng.normal(size=n)
    x = solve_tridiagonal(a, d, c, b)
    assert x == pytest.approx(np.linalg.solve(dense_from(a, d, c, n), b), rel=1e-10, abs=1e-12)


def test_realistic_column_size_is_stable():
    # A distillation-like system: positive diagonals, negative off-diagonals,
    # row sums near zero except the ends.
    n = 100
    a = np.full(n - 1, -0.4)
    c = np.full(n - 1, -0.4)
    d = np.full(n, 1.0)
    d[0] = d[-1] = 0.6
    b = np.zeros(n)
    b[0], b[-1] = 1.0, 1.0
    x = solve_tridiagonal(a, d, c, b)
    assert np.all(np.isfinite(x))
    assert x[0] > 0 and x[-1] > 0


def test_singular_system_raises():
    # Second pivot is 1 - 1*1 = 0 after elimination.
    with pytest.raises(SingularTridiagonalError):
        solve_tridiagonal([1.0], [1.0, 1.0], [1.0], [1.0, 1.0])


def test_inconsistent_lengths_raise():
    with pytest.raises(ValueError):
        solve_tridiagonal([1.0], [1.0, 2.0], [], [1.0])
    with pytest.raises(ValueError):
        solve_tridiagonal([], [1.0], [], [1.0, 2.0])


def test_empty_system():
    assert solve_tridiagonal([], [], [], []).size == 0


def test_inputs_not_mutated():
    a, d, c, b = [-1.0], [2.0, 3.0], [-1.0], [5.0, 9.0]
    snapshots = (list(a), list(d), list(c), list(b))
    solve_tridiagonal(a, d, c, b)
    assert (a, d, c, b) == snapshots


# ---------------------------------------------------------------- contracts
def test_column_spec_validates():
    with pytest.raises(ValueError):
        ColumnSpec(stages=2, feed_stage=1, top_pressure_kPa=100.0)
    with pytest.raises(ValueError):
        ColumnSpec(stages=10, feed_stage=11, top_pressure_kPa=100.0)
    with pytest.raises(ValueError):
        ColumnSpec(stages=10, feed_stage=5, top_pressure_kPa=0.0)
    with pytest.raises(ValueError):
        ColumnSpec(stages=10, feed_stage=5, top_pressure_kPa=100.0,
                   side_draws=(SideDrawSpec("A", 1), SideDrawSpec("A", 2)))
    with pytest.raises(ValueError):
        SideDrawSpec("A", 0)
    with pytest.raises(ValueError):
        SideDrawSpec("A", 3, molar_flow_mol_s=0.0)


def test_stage_pressure_profile():
    spec = ColumnSpec(stages=11, feed_stage=6, top_pressure_kPa=100.0,
                      column_pressure_drop_kPa=50.0)
    assert spec.stage_pressure_kPa(1) == pytest.approx(100.0)
    assert spec.stage_pressure_kPa(11) == pytest.approx(150.0)
    assert spec.stage_pressure_kPa(6) == pytest.approx(125.0)
    with pytest.raises(ValueError):
        spec.stage_pressure_kPa(0)


def test_column_result_validates():
    with pytest.raises(ValueError):
        ColumnResult(converged=True, iterations=1, residual=0.0,
                     temperatures_K=(300.0, 400.0),
                     vapor_flows_mol_s=(1.0,),
                     liquid_flows_mol_s=(1.0, 1.0),
                     compositions=({"A": 1.0}, {"A": 1.0}))


def test_ideal_provider_is_accepted_by_the_solver_protocol():
    class DummySolver:
        name = "dummy"

        def solve(self, feed, spec, provider):
            return ColumnResult(converged=True, iterations=0, residual=0.0,
                                temperatures_K=(feed.T,), vapor_flows_mol_s=(0.0,),
                                liquid_flows_mol_s=(0.0,), compositions=({},))

    assert isinstance(DummySolver(), ColumnSolver)
    res = DummySolver().solve(Stream(flow=1.0), ColumnSpec(stages=3, feed_stage=2,
                                                          top_pressure_kPa=101.325),
                              IdealThermo())
    assert res.converged
