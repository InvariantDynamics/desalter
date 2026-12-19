"""Pseudo-component slate and property mixing (SPEC §3.2)."""
from __future__ import annotations

# Fixed pseudo-component slate. Each has:
#   mw: molecular weight (kg/kmol)
#   cp_a, cp_b: cp(T) = cp_a + cp_b * (T - 298.15)  [kJ/(kg*K)]
#   tb: normal boiling point (K)
COMPONENTS: dict[str, dict[str, float]] = {
    "H2":        {"mw": 2.016,  "cp_a": 14.30, "cp_b": 0.0005, "tb": 20.3},
    "FUEL_GAS":  {"mw": 19.5,   "cp_a": 2.20,  "cp_b": 0.0012, "tb": 130.0},
    "H2S":       {"mw": 34.08,  "cp_a": 1.00,  "cp_b": 0.0004, "tb": 212.8},
    "ETHYLENE":  {"mw": 28.05,  "cp_a": 1.55,  "cp_b": 0.0010, "tb": 169.4},
    "PROPYLENE": {"mw": 42.08,  "cp_a": 1.60,  "cp_b": 0.0010, "tb": 225.4},
    "LPG":       {"mw": 48.0,   "cp_a": 2.30,  "cp_b": 0.0010, "tb": 260.0},
    "BTX":       {"mw": 86.0,   "cp_a": 1.70,  "cp_b": 0.0009, "tb": 370.0},
    "NAPHTHA":   {"mw": 105.0,  "cp_a": 2.00,  "cp_b": 0.0008, "tb": 420.0},
    "KEROSENE":  {"mw": 160.0,  "cp_a": 2.10,  "cp_b": 0.0007, "tb": 500.0},
    "DIESEL":    {"mw": 210.0,  "cp_a": 2.10,  "cp_b": 0.0007, "tb": 580.0},
    "VGO":       {"mw": 370.0,  "cp_a": 2.20,  "cp_b": 0.0006, "tb": 720.0},
    "RESID":     {"mw": 650.0,  "cp_a": 2.30,  "cp_b": 0.0005, "tb": 900.0},
    "COKE":      {"mw": 900.0,  "cp_a": 1.60,  "cp_b": 0.0004, "tb": 1400.0},
}

SLATE: list[str] = list(COMPONENTS.keys())

# Real species for the activity-model / rigorous path. Deliberately separate
# from COMPONENTS: the lumped slate (and every dataset) stays unchanged.
REAL_COMPONENTS: dict[str, dict[str, float]] = {
    "WATER":   {"mw": 18.015, "cp_a": 4.18, "cp_b": 0.0010, "tb": 373.15},
    "ETHANOL": {"mw": 46.068, "cp_a": 2.44, "cp_b": 0.0020, "tb": 351.45},
}

_DEFAULT = {"mw": 100.0, "cp_a": 2.0, "cp_b": 0.0007, "tb": 500.0}


def component_data(name: str) -> dict[str, float]:
    """Properties for a slate or real species; the default when unknown."""
    return COMPONENTS.get(name) or REAL_COMPONENTS.get(name) or _DEFAULT


def mix_props(comp: dict[str, float], T: float = 298.15) -> dict[str, float]:
    """Mass-weighted mixture properties -> dict(mw, cp)."""
    total = sum(comp.values())
    if total <= 0:
        return {"mw": 0.0, "cp": 0.0}
    mw = 0.0
    cp = 0.0
    for name, frac in comp.items():
        p = component_data(name)
        w = frac / total
        mw += w * p["mw"]
        cp += w * (p["cp_a"] + p["cp_b"] * (T - 298.15))
    return {"mw": mw, "cp": cp}
