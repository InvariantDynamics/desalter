"""desalter: open-source refinery and petrochemical simulator for AI world modeling."""
from .core.engine import RunResult, Simulation  # noqa: F401
from .core.stream import Stream  # noqa: F401
from .core.unit import UnitBase  # noqa: F401
from .scenarios.loader import load_scenario, run_scenario  # noqa: F401

__version__ = "0.1.0"

__all__ = ["Simulation", "RunResult", "Stream", "UnitBase",
           "run_scenario", "load_scenario", "__version__"]
