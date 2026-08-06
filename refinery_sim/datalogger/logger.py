"""BufferedLogger (SPEC §6): buffers records, writes dataset files on flush().

Contract used by the engine (duck-typed):

    logger = BufferedLogger(schema, out_dir)
    logger.log_sensors(t, {tag: (value, unit_id, kind), ...})
    logger.log_composition(t, stream_id, comp)     # comp: dict[component, mass_frac]
    logger.log_fault_event(...)                    # recorded to faults.csv
    logger.log_fault_labels(t, active_faults)      # one row per (t, active fault)
    logger.flush()                                 # writes all §6 files
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from . import schema as _schema

__version__ = "0.1.0"

# Default physical-range metadata per measurement kind, used to build the
# meta.json tag dictionary when the caller does not supply one.
_MEAS_META: dict[str, dict[str, Any]] = {
    "T": {"description": "temperature", "unit": "K", "range": [250.0, 1200.0]},
    "P": {"description": "pressure", "unit": "kPa", "range": [50.0, 6000.0]},
    "F": {"description": "flow", "unit": "kg/s", "range": [-0.05, 500.0]},
    "FLOW": {"description": "flow", "unit": "kg/s", "range": [-0.05, 500.0]},
    "RMS": {"description": "vibration RMS", "unit": "mm/s", "range": [0.0, 25.0]},
    "STATUS": {"description": "binary equipment status", "unit": "0/1", "range": [0.0, 1.0]},
    "EFFICIENCY": {"description": "hydraulic efficiency", "unit": "-", "range": [0.0, 1.0]},
    "H2S": {"description": "H2S flow", "unit": "kg/s", "range": [-0.05, 500.0]},
    "L": {"description": "level", "unit": "%", "range": [0.0, 100.0]},
    "LEVEL": {"description": "level", "unit": "%", "range": [-1.0, 101.0]},
    "V": {"description": "valve position", "unit": "%", "range": [0.0, 100.0]},
    "VALVE": {"description": "valve position", "unit": "%", "range": [-1.0, 101.0]},
    "SP": {"description": "setpoint", "unit": "", "range": [0.0, 2000.0]},
    "X": {"description": "composition / quality", "unit": "-", "range": [0.0, 1.0]},
    "A": {"description": "catalyst activity", "unit": "-", "range": [0.0, 1.0]},
    "ACT": {"description": "catalyst activity", "unit": "-", "range": [-0.01, 1.01]},
    "CONV": {"description": "conversion", "unit": "-", "range": [-0.01, 1.01]},
    "RECOVERY": {"description": "recovery fraction", "unit": "-", "range": [0.0, 1.0]},
    "RATIO": {"description": "ratio", "unit": "-", "range": [0.0, 5.0]},
    "PERIOD": {"description": "cycle period", "unit": "s", "range": [0.0, 1.0e6]},
    "BENZENE": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "TOLUENE": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "XYLENE": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    # FlowSplitter per-port split fractions (tag: <UNIT>.SPLIT.<PORT>.01)
    "REFORMER": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "CRACKER": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "HYDROCRACKER": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "DIESEL_HT": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
    "NAPHTHA_HT": {"description": "split fraction", "unit": "-", "range": [0.0, 1.0]},
}


class BufferedLogger:
    """Buffers sensor/composition/fault records and writes the §6 dataset."""

    def __init__(
        self,
        schema: Any = None,
        out_dir: str | Path = ".",
        tag_dict: dict[str, dict[str, Any]] | None = None,
        run_config: dict[str, Any] | None = None,
        dt: float = 1.0,
        sample_every: int = 60,
        buffer_size: int = 100_000,
    ) -> None:
        self.schema = schema if schema is not None else _schema
        self.out_dir = Path(out_dir)
        self.tag_dict: dict[str, dict[str, Any]] = dict(tag_dict or {})
        self.run_config = dict(run_config or {})
        self.dt = float(dt)
        self.sample_every = int(sample_every)
        self.buffer_size = int(buffer_size)

        self._sensor_rows: list[tuple[float, str, float, str, str]] = []
        self._comp_rows: list[tuple[float, str, str, float]] = []
        self._fault_event_rows: list[dict[str, Any]] = []
        self._fault_label_rows: list[tuple[float, str, str, str, float, bool]] = []
        self._flushed = False

    # ------------------------------------------------------------------ log
    def log_sensors(
        self, t: float, readings: dict[str, tuple[float, str, str]]
    ) -> None:
        """Buffer one sample of sensor/actuator/setpoint readings.

        ``readings`` maps tag -> (value, unit_id, kind) where kind is one of
        {"sensor", "actuator", "setpoint"}.
        """
        ft = float(t)
        for tag, (value, unit_id, kind) in readings.items():
            if kind not in _schema.KINDS:
                raise ValueError(f"invalid kind {kind!r} for tag {tag!r}")
            self._sensor_rows.append((ft, tag, float(value), str(unit_id), kind))
            self._register_tag(tag, unit_id, kind)

    def log_composition(
        self, t: float, stream_id: str, comp: dict[str, float]
    ) -> None:
        """Buffer one sample of stream composition (mass fractions)."""
        ft = float(t)
        for component, frac in comp.items():
            self._comp_rows.append((ft, str(stream_id), str(component), float(frac)))

    def log_fault_event(
        self,
        fault_id: str,
        fault_type: str,
        unit: str,
        start_s: float,
        end_s: float | None,
        severity: float,
        description: str = "",
    ) -> None:
        """Record a fault injection/clearing window for faults.csv."""
        self._fault_event_rows.append({
            "fault_id": str(fault_id),
            "fault_type": str(fault_type),
            "unit": str(unit),
            "start_s": float(start_s),
            "end_s": float(end_s) if end_s is not None else float("nan"),
            "severity": float(severity),
            "description": str(description),
        })

    def log_fault_labels(self, t: float, active_faults: Iterable[Any]) -> None:
        """Buffer one label row per (sample time, active fault).

        ``active_faults`` items may be Fault objects (with id/unit/fault_type/
        severity attributes) or plain dicts with those keys.
        """
        ft = float(t)
        for f in active_faults:
            if isinstance(f, dict):
                fid, unit, ftype, sev = (
                    f["id"], f["unit"], f["fault_type"], f["severity"])
            else:
                fid, unit, ftype, sev = f.id, f.unit, f.fault_type, f.severity
            self._fault_label_rows.append(
                (ft, str(fid), str(unit), str(ftype), float(sev), True))

    # ---------------------------------------------------------------- flush
    def flush(self) -> dict[str, Path]:
        """Write all §6 dataset files and return their paths."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        paths = {
            "sensors": self.out_dir / "sensors.parquet",
            "compositions": self.out_dir / "compositions.parquet",
            "faults": self.out_dir / "faults.csv",
            "fault_labels": self.out_dir / "fault_labels.parquet",
            "meta": self.out_dir / "meta.json",
        }
        self.sensors_frame().to_parquet(paths["sensors"], index=False)
        self.compositions_frame().to_parquet(paths["compositions"], index=False)
        self.faults_frame().to_csv(paths["faults"], index=False)
        self.fault_labels_frame().to_parquet(paths["fault_labels"], index=False)
        paths["meta"].write_text(json.dumps(self.meta(), indent=2))
        self._flushed = True
        return paths

    # -------------------------------------------------------------- frames
    def sensors_frame(self) -> pd.DataFrame:
        if not self._sensor_rows:
            return _schema.empty_sensors()
        df = pd.DataFrame(self._sensor_rows, columns=list(_schema.SENSORS_SCHEMA))
        return df.astype(_schema.SENSORS_SCHEMA)

    def compositions_frame(self) -> pd.DataFrame:
        if not self._comp_rows:
            return _schema.empty_compositions()
        df = pd.DataFrame(self._comp_rows, columns=list(_schema.COMPOSITIONS_SCHEMA))
        return df.astype(_schema.COMPOSITIONS_SCHEMA)

    def fault_labels_frame(self) -> pd.DataFrame:
        if not self._fault_label_rows:
            return _schema.empty_fault_labels()
        df = pd.DataFrame(
            self._fault_label_rows, columns=list(_schema.FAULT_LABELS_SCHEMA))
        return df.astype(_schema.FAULT_LABELS_SCHEMA)

    def faults_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self._fault_event_rows, columns=_schema.FAULTS_CSV_COLUMNS)

    def meta(self) -> dict[str, Any]:
        return {
            "package_version": __version__,
            "dt": self.dt,
            "sample_every": self.sample_every,
            "sampling_rate_hz": 1.0 / (self.dt * self.sample_every),
            "pseudo_components": list(_schema.PSEUDO_COMPONENTS),
            "run_config": self.run_config,
            "tags": self.tag_dict,
        }

    # -------------------------------------------------------------- helpers
    def _register_tag(self, tag: str, unit_id: str, kind: str) -> None:
        if tag in self.tag_dict:
            return
        meas = tag.split(".")[-2] if len(tag.split(".")) >= 3 else tag
        meta = _MEAS_META.get(meas, {"description": meas, "unit": "", "range": None})
        self.tag_dict[tag] = {
            "unit_id": unit_id,
            "kind": kind,
            "description": f"{unit_id} {meta['description']}",
            "engineering_units": meta["unit"],
            "expected_range": meta["range"],
        }
