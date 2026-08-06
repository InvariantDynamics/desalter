"""Schema validation of BufferedLogger output using mock data (SPEC §6)."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from refinery_sim.datalogger import schema
from refinery_sim.datalogger.logger import BufferedLogger
from refinery_sim.datalogger.tags import is_valid_tag, make_tag, parse_tag
from refinery_sim.faults.library import Fouling, SensorBias
from refinery_sim.scenarios.loader import load_scenario


# --------------------------------------------------------------- mock engine
class MockUnit:
    """Duck-typed unit exposing sensors()/actuators() per SPEC §3.3."""

    def __init__(self, name):
        self.name = name

    def sensors(self):
        return {"REACTOR.T.01": 780.5, "FEED.F.01": 42.1}

    def actuators(self):
        return {"CAT.V.01": 55.0}


def _collect_readings(units):
    out = {}
    for u in units:
        for suffix, value in u.sensors().items():
            out[f"{u.name}.{suffix}"] = (value, u.name, "sensor")
        for suffix, value in u.actuators().items():
            out[f"{u.name}.{suffix}"] = (value, u.name, "actuator")
    out["FCC.REACTOR.T.SP"] = (800.0, "FCC", "setpoint")
    return out


@pytest.fixture()
def run_dir(tmp_path):
    units = [MockUnit("FCC"), MockUnit("CDU")]
    faults = [
        Fouling(id="F1", unit="FCC", start=60.0, end=120.0, severity=0.7,
                description="coil fouling"),
        SensorBias(id="F2", unit="CDU", start=120.0, end=180.0, severity=0.5),
    ]
    logger = BufferedLogger(schema, tmp_path, run_config={"name": "mock"},
                            dt=1.0, sample_every=60)
    comp = {"NAPHTHA": 0.6, "DIESEL": 0.4}
    for step in (0, 60, 120, 180):
        logger.log_sensors(float(step), _collect_readings(units))
        logger.log_composition(float(step), "CDU.naphtha", comp)
        active = [f for f in faults if f.is_active(float(step))]
        logger.log_fault_labels(float(step), active)
    for f in faults:
        logger.log_fault_event(f.id, f.fault_type, f.unit, f.start, f.end,
                               f.severity, f.description)
    paths = logger.flush()
    return tmp_path, paths


# -------------------------------------------------------------------- tags
class TestTags:
    def test_make_parse_roundtrip(self):
        tag = make_tag("fcc", "REACTOR.T", 1)
        assert tag == "FCC.REACTOR.T.01"
        assert parse_tag(tag) == ("FCC", "REACTOR.T", "01")
        assert is_valid_tag(tag)

    def test_invalid(self):
        assert not is_valid_tag("fcc")
        with pytest.raises(ValueError):
            parse_tag("NOSEP")


# ------------------------------------------------------------------ dataset
class TestDataset:
    def test_all_files_exist(self, run_dir):
        _, paths = run_dir
        for p in paths.values():
            assert p.exists()

    def test_sensors_parquet_schema(self, run_dir):
        tmp, _ = run_dir
        df = pd.read_parquet(tmp / "sensors.parquet")
        schema.validate_sensors(df)
        assert set(df["kind"]) == {"sensor", "actuator", "setpoint"}
        assert (df["time_s"] >= 0).all()
        assert {"FCC.REACTOR.T.01", "FCC.CAT.V.01"} <= set(df["tag"])
        # long format: one row per (time, tag)
        assert not df.duplicated(subset=["time_s", "tag"]).any()

    def test_compositions_parquet_schema(self, run_dir):
        tmp, _ = run_dir
        df = pd.read_parquet(tmp / "compositions.parquet")
        schema.validate_compositions(df)
        assert set(df["component"]) == {"NAPHTHA", "DIESEL"}
        totals = df.groupby(["time_s", "stream_id"])["mass_frac"].sum()
        assert (abs(totals - 1.0) < 1e-6).all()

    def test_faults_csv_columns(self, run_dir):
        tmp, _ = run_dir
        df = pd.read_csv(tmp / "faults.csv")
        assert list(df.columns) == schema.FAULTS_CSV_COLUMNS
        assert set(df["fault_id"]) == {"F1", "F2"}
        assert set(df["fault_type"]) == {"Fouling", "SensorBias"}

    def test_fault_labels_schema_and_windows(self, run_dir):
        tmp, _ = run_dir
        labels = pd.read_parquet(tmp / "fault_labels.parquet")
        schema.validate_fault_labels(labels)
        assert labels["active"].all()
        # §8.4: labels match faults.csv windows.
        faults = pd.read_csv(tmp / "faults.csv")
        for _, row in labels.iterrows():
            win = faults[faults["fault_id"] == row["fault_id"]].iloc[0]
            assert win["start_s"] <= row["time_s"] < win["end_s"]
        # F1 active at t=60 only; F2 at t=120 only.
        f1 = labels[labels["fault_id"] == "F1"]
        assert list(f1["time_s"]) == [60.0]

    def test_meta_json(self, run_dir):
        tmp, _ = run_dir
        meta = json.loads((tmp / "meta.json").read_text())
        assert meta["pseudo_components"] == schema.PSEUDO_COMPONENTS
        assert meta["dt"] == 1.0 and meta["sample_every"] == 60
        assert meta["run_config"] == {"name": "mock"}
        assert "package_version" in meta
        tag = meta["tags"]["FCC.REACTOR.T.01"]
        assert set(tag) >= {"description", "engineering_units",
                            "expected_range", "kind", "unit_id"}

    def test_empty_flush_writes_valid_files(self, tmp_path):
        logger = BufferedLogger(schema, tmp_path)
        paths = logger.flush()
        schema.validate_sensors(pd.read_parquet(paths["sensors"]))
        schema.validate_compositions(pd.read_parquet(paths["compositions"]))
        schema.validate_fault_labels(pd.read_parquet(paths["fault_labels"]))

    def test_invalid_kind_rejected(self, tmp_path):
        logger = BufferedLogger(schema, tmp_path)
        with pytest.raises(ValueError):
            logger.log_sensors(0.0, {"CDU.T.01": (300.0, "CDU", "bogus")})

    def test_schema_validator_catches_bad_columns(self):
        df = pd.DataFrame({"time_s": [0.0], "tag": ["A.B.C.01"]})
        with pytest.raises(ValueError):
            schema.validate_sensors(df)


# ----------------------------------------------------------------- scenarios
class TestScenarioLoader:
    @pytest.mark.parametrize("name", ["normal_72h", "fault_campaign"])
    def test_packaged_scenarios_load(self, name):
        from pathlib import Path
        path = Path(__file__).parents[1] / "refinery_sim" / "scenarios" / f"{name}.yaml"
        cfg = load_scenario(path)
        assert cfg.duration_s == 259200.0
        assert cfg.dt == 1.0 and cfg.sample_every == 60
        assert abs(sum(cfg.feed.comp.values()) - 1.0) < 1e-9
        assert len(cfg.units) >= 10 and len(cfg.topology) >= 10
        assert len(cfg.control_loops) >= 4

    def test_fault_campaign_covers_all_fault_types(self):
        from pathlib import Path
        path = Path(__file__).parents[1] / "refinery_sim" / "scenarios" / "fault_campaign.yaml"
        cfg = load_scenario(path)
        types = {f.fault_type for f in cfg.faults}
        assert len(types) >= 6
        assert types == {
            "Fouling", "PumpTrip", "ValveStiction", "SensorDrift",
            "SensorBias", "FeedChange", "CatalystDecay", "UtilityLoss",
        }
        faults = cfg.build_faults()
        assert all(0 < f.severity <= 1 for f in faults)
        assert all(0 <= f.start < cfg.duration_s for f in faults)
        assert all(f.end is None or f.start < f.end <= cfg.duration_s
                   for f in faults)

    def test_bad_fault_type_rejected(self, tmp_path):
        p = tmp_path / "bad.yaml"
        p.write_text(
            "faults:\n  - {id: X, fault_type: Explosion, unit: FCC, start: 0}\n")
        with pytest.raises(Exception):
            load_scenario(p)
