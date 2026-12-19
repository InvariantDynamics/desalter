"""Oracle harness: fixture models, interim generator, comparison, runners."""
from .compare import Deviation, OracleReport, ProductResult, compare
from .models import ORACLE_SCHEMA_MODELS, CduOracleCase
from .runner import nearest_slate_component, run_lumped_cdu

__all__ = [
    "CduOracleCase",
    "Deviation",
    "ORACLE_SCHEMA_MODELS",
    "OracleReport",
    "ProductResult",
    "compare",
    "nearest_slate_component",
    "run_lumped_cdu",
]
