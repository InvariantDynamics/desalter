"""Unit registry: config `type` string (case-insensitive) -> UnitBase subclass."""
from .aromatics import AromaticsComplex
from .assay_cdu import AssayCDU
from .cdu import CrudeUnit
from .coker import DelayedCoker
from .fcc import FluidCatCracker
from .hydrocracker import Hydrocracker
from .hydrotreater import Hydrotreater
from .polymer import Polymerizer
from .pump_train import DutyStandbyPumpTrain, PumpAsset, PumpTruthState
from .reformer import NaphthaReformer
from .splitter import FlowSplitter
from .steam_cracker import SteamCracker
from .sulfur import SulfurUnit

UNIT_TYPES = {
    "cdu": CrudeUnit,
    "crudeunit": CrudeUnit,
    "assaycdu": AssayCDU,
    "assay_cdu": AssayCDU,
    "fcc": FluidCatCracker,
    "fluidcatcracker": FluidCatCracker,
    "hydrocracker": Hydrocracker,
    "coker": DelayedCoker,
    "delayedcoker": DelayedCoker,
    "hydrotreater": Hydrotreater,
    "reformer": NaphthaReformer,
    "naphthareformer": NaphthaReformer,
    "sulfur": SulfurUnit,
    "sulfurunit": SulfurUnit,
    "sulfurblock": SulfurUnit,
    "splitter": FlowSplitter,
    "flowsplitter": FlowSplitter,
    "steam_cracker": SteamCracker,
    "steamcracker": SteamCracker,
    "aromatics": AromaticsComplex,
    "aromaticscomplex": AromaticsComplex,
    "polymer": Polymerizer,
    "polymerizer": Polymerizer,
    "dutystandbypumptrain": DutyStandbyPumpTrain,
    "pump_train": DutyStandbyPumpTrain,
}

__all__ = ["UNIT_TYPES", "CrudeUnit", "FluidCatCracker", "Hydrocracker", "DelayedCoker",
           "Hydrotreater", "NaphthaReformer", "SulfurUnit", "SteamCracker",
           "AromaticsComplex", "Polymerizer", "DutyStandbyPumpTrain", "PumpAsset",
           "PumpTruthState"]
