"""Dataset schema definitions (SPEC §6).

Files written per run:
- sensors.parquet   long format: time_s, tag, value, unit_id, kind
- compositions.parquet: time_s, stream_id, component, mass_frac
- faults.csv: fault_id, fault_type, unit, start_s, end_s, severity, description
- fault_labels.parquet: time_s, fault_id, unit, fault_type, severity, active
- meta.json: run config, tag dictionary, pseudo-components, dt, sampling, version
"""
from __future__ import annotations

from typing import Any

import pandas as pd

PSEUDO_COMPONENTS = [
    "LPG", "NAPHTHA", "KEROSENE", "DIESEL", "VGO", "RESID", "FUEL_GAS",
    "H2", "H2S", "ETHYLENE", "PROPYLENE", "BTX", "COKE",
]

KINDS = ("sensor", "actuator", "setpoint")

SENSORS_SCHEMA: dict[str, str] = {
    "time_s": "float64",
    "tag": "object",
    "value": "float64",
    "unit_id": "object",
    "kind": "object",
}

COMPOSITIONS_SCHEMA: dict[str, str] = {
    "time_s": "float64",
    "stream_id": "object",
    "component": "object",
    "mass_frac": "float64",
}

FAULT_LABELS_SCHEMA: dict[str, str] = {
    "time_s": "float64",
    "fault_id": "object",
    "unit": "object",
    "fault_type": "object",
    "severity": "float64",
    "active": "bool",
}

FAULTS_CSV_COLUMNS = [
    "fault_id", "fault_type", "unit", "start_s", "end_s", "severity", "description",
]


def empty_sensors() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in SENSORS_SCHEMA.items()})


def empty_compositions() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in COMPOSITIONS_SCHEMA.items()})


def empty_fault_labels() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in FAULT_LABELS_SCHEMA.items()})


def validate_sensors(df: pd.DataFrame) -> None:
    _check(df, SENSORS_SCHEMA)
    bad = set(df["kind"].unique()) - set(KINDS)
    if bad:
        raise ValueError(f"invalid kind values: {bad}")


def validate_compositions(df: pd.DataFrame) -> None:
    _check(df, COMPOSITIONS_SCHEMA)


def validate_fault_labels(df: pd.DataFrame) -> None:
    _check(df, FAULT_LABELS_SCHEMA)


def _dtype_ok(actual: Any, expected: str) -> bool:
    """Tolerant dtype match: exact string match or a compatible alias.

    pandas 3 infers string columns as the new ``str`` dtype (StringDtype)
    instead of ``object``; both spellings are accepted for schema entries
    declared as ``object``. Numeric/bool entries accept any dtype of the
    same kind (e.g. nullable ``Float64`` for ``float64``).
    """
    if str(actual) == expected:
        return True
    if expected == "object":
        return (pd.api.types.is_string_dtype(actual)
                or isinstance(actual, pd.StringDtype)
                or str(actual).lower() in ("str", "string", "string[python]",
                                           "string[pyarrow]", "large_string"))
    if expected.startswith("float"):
        return bool(pd.api.types.is_float_dtype(actual))
    if expected.startswith("int"):
        return bool(pd.api.types.is_integer_dtype(actual))
    if expected == "bool":
        return bool(pd.api.types.is_bool_dtype(actual))
    return False


def _check(df: pd.DataFrame, schema: dict[str, str]) -> None:
    if list(df.columns) != list(schema):
        raise ValueError(
            f"column mismatch: {list(df.columns)} != {list(schema)}")
    for col, dtype in schema.items():
        if not _dtype_ok(df[col].dtype, dtype):
            raise ValueError(f"column {col!r}: dtype {df[col].dtype} != {dtype}")
