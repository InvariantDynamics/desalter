"""Tridiagonal linear solve (Thomas algorithm) for the column inner loop.

The Inside-Out inner loop solves one tridiagonal system per component and
sweep. The Thomas algorithm is O(n) and stable for the diagonally dominant
systems a column mass balance produces. No pivoting is performed: a singular
or near-singular pivot raises instead of returning garbage.
"""
from __future__ import annotations

import numpy as np

# Relative pivot floor: |pivot| <= _EPS * scale counts as singular.
_EPS = 1e-14


class SingularTridiagonalError(ValueError):
    """The tridiagonal system has a zero (or numerically zero) pivot."""


def solve_tridiagonal(lower, diag, upper, rhs) -> np.ndarray:
    """Solve ``A x = rhs`` for tridiagonal ``A``.

    Parameters
    ----------
    lower : sequence, length n-1
        Sub-diagonal entries ``A[i, i-1]``.
    diag : sequence, length n
        Main diagonal ``A[i, i]``.
    upper : sequence, length n-1
        Super-diagonal entries ``A[i, i+1]``.
    rhs : sequence, length n
        Right-hand side.

    Returns
    -------
    numpy.ndarray
        The solution vector, float64.

    Raises
    ------
    ValueError
        If the lengths are inconsistent.
    SingularTridiagonalError
        If a pivot vanishes during elimination.

    The inputs are never mutated.
    """
    d = np.asarray(diag, dtype=float).reshape(-1)
    a = np.asarray(lower, dtype=float).reshape(-1)
    c = np.asarray(upper, dtype=float).reshape(-1)
    b = np.asarray(rhs, dtype=float).reshape(-1)
    n = d.size
    if a.size != max(n - 1, 0) or c.size != max(n - 1, 0) or b.size != n:
        raise ValueError(
            f"inconsistent tridiagonal lengths: n={n}, lower={a.size}, "
            f"upper={c.size}, rhs={b.size}")
    if n == 0:
        return np.empty(0, dtype=float)

    scale = max(float(np.max(np.abs(d))), 1.0)
    floor = _EPS * scale

    # Forward elimination: A -> upper triangular (c', d').
    cp = np.empty(max(n - 1, 0), dtype=float)
    dp = np.empty(n, dtype=float)
    pivot = d[0]
    if abs(pivot) <= floor:
        raise SingularTridiagonalError(f"zero pivot at stage 0: {pivot!r}")
    dp[0] = b[0] / pivot
    if n > 1:
        cp[0] = c[0] / pivot
    for i in range(1, n):
        # Eliminate the sub-diagonal entry with the previous row.
        m = d[i] - a[i - 1] * cp[i - 1]
        if abs(m) <= floor:
            raise SingularTridiagonalError(f"zero pivot at stage {i}: {m!r}")
        if i < n - 1:
            cp[i] = c[i] / m
        dp[i] = (b[i] - a[i - 1] * dp[i - 1]) / m

    # Back substitution.
    x = np.empty(n, dtype=float)
    x[n - 1] = dp[n - 1]
    for i in range(n - 2, -1, -1):
        x[i] = dp[i] - cp[i] * x[i + 1]
    return x
