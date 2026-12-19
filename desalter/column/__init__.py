"""Column solver contracts and the tridiagonal kernel."""
from .inner import InnerResult, inner_loop, total_liquid_flows
from .mesh import (MeshResiduals, StageLoad, StageState, mesh_residuals,
                   mesh_residuals_for_spec)
from .outer import BoundaryFlows, OuterResult, boundary_from_specs, outer_loop
from .solver import ColumnResult, ColumnSolver, ColumnSpec, SideDrawSpec
from .tridiagonal import SingularTridiagonalError, solve_tridiagonal

__all__ = [
    "BoundaryFlows",
    "ColumnResult",
    "ColumnSolver",
    "ColumnSpec",
    "InnerResult",
    "MeshResiduals",
    "OuterResult",
    "SideDrawSpec",
    "SingularTridiagonalError",
    "StageLoad",
    "StageState",
    "boundary_from_specs",
    "inner_loop",
    "mesh_residuals",
    "mesh_residuals_for_spec",
    "outer_loop",
    "solve_tridiagonal",
    "total_liquid_flows",
]
