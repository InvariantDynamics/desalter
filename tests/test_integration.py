"""End-to-end integration tests: ScenarioConfig -> engine -> §6 dataset.

Covers the wiring between the two halves of the package: config
normalization, control-loop glue, fault scheduler -> units -> faults.csv /
fault_labels.parquet, and the BufferedLogger dataset contract.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from refinery_sim import Simulation, Stream, UnitBase, run_scenario
from refinery_sim.control.loop import ControlLoop
from refinery_sim.datalogger import schema
from refinery_sim.faults.scheduler import Scheduler
from refinery_sim.scenarios.loader import load_scenario

SCEN = Path(__file__).parents[1] / "refinery_sim" / "scenarios"


@pytest.fixture(scope="module")
def normal_cfg():
    return load_scenario(SCEN / "normal_72h.yaml")


@pytest.fixture(scope="module")
def fault_run(tmp_path_factory):
    """4 h fault campaign with windows compressed 18x so all faults fire."""
    cfg = load_scenario(SCEN / "fault_campaign.yaml")
    faults = [
        f.model_copy(update={
            "start": f.start / 18.0,
            "end": f.end / 18.0 if f.end is not None else None})
        for f in cfg.faults
    ]
    out = tmp_path_factory.mktemp("fault_run")
    cfg = cfg.model_copy(update={"duration_s": 4 * 3600.0, "faults": faults,
                                 "out_dir": str(out)})
    return out, Simulation(cfg).run()


class TestScenarioConfigIntegration:
    def test_builds_full_flowsheet(self, normal_cfg):
        sim = Simulation(normal_cfg)
        assert len(sim.units) == 14
        assert isinstance(sim.scheduler, Scheduler) is False or sim.scheduler is None
        assert len(sim.control_loops) == 5
        assert all(isinstance(c, ControlLoop) for c in sim.control_loops)
        # §5 flowsheet fully wired
        assert ("FEED", "CDU", "crude_in") in sim.feed_edges
        assert len(sim.edges) == 19

    def test_temperature_loop_tracks_setpoint(self, normal_cfg):
        sim = Simulation(normal_cfg)
        for _ in range(3600):
            sim.step()
        cdu = sim.units["CDU"]
        assert cdu.T_furnace == pytest.approx(640.0, abs=2.0)
        # feed flow loop drove the valve and the actual feed flow
        assert cdu.inputs["crude_in"].flow == pytest.approx(200.0, rel=0.02)

    def test_mass_closure_short_run(self, normal_cfg):
        sim = Simulation(normal_cfg)
        for _ in range(1800):  # warmup
            sim.step()
        ia = oa = 0.0
        for _ in range(3600):
            sim.step()
            fi, fo = sim.boundary_flows()
            ia += fi * sim.dt
            oa += fo * sim.dt
        assert abs(ia - oa) / ia < 0.01

    def test_run_scenario_export(self, normal_cfg, tmp_path):
        res = run_scenario(SCEN / "normal_72h.yaml", out_dir=tmp_path,
                           duration=600.0)
        assert (tmp_path / "sensors.parquet").exists()
        assert res.wall_time_s > 0


class TestFaultCampaignDataset:
    def test_all_dataset_files_with_exact_schemas(self, fault_run):
        out, res = fault_run
        for name in ("sensors.parquet", "compositions.parquet", "faults.csv",
                     "fault_labels.parquet", "meta.json"):
            assert (out / name).exists(), name
        schema.validate_sensors(pd.read_parquet(out / "sensors.parquet"))
        schema.validate_compositions(pd.read_parquet(out / "compositions.parquet"))
        schema.validate_fault_labels(pd.read_parquet(out / "fault_labels.parquet"))
        faults = pd.read_csv(out / "faults.csv")
        assert list(faults.columns) == schema.FAULTS_CSV_COLUMNS
        assert len(faults) == 10

    def test_all_fault_types_injected(self, fault_run):
        out, _ = fault_run
        faults = pd.read_csv(out / "faults.csv")
        assert set(faults["fault_type"]) == {
            "Fouling", "PumpTrip", "ValveStiction", "SensorDrift",
            "SensorBias", "FeedChange", "CatalystDecay", "UtilityLoss"}

    def test_fault_labels_match_windows(self, fault_run):
        out, _ = fault_run
        labels = pd.read_parquet(out / "fault_labels.parquet")
        faults = pd.read_csv(out / "faults.csv")
        merged = labels.merge(faults, on="fault_id")
        assert ((merged["time_s"] >= merged["start_s"])
                & (merged["time_s"] < merged["end_s"])).all()
        # one label per (sample time, active fault) — exact count
        sensors = pd.read_parquet(out / "sensors.parquet")
        times = sorted(sensors["time_s"].unique())
        expected = sum(1 for _, r in faults.iterrows() for t in times
                       if r.start_s <= t < r.end_s)
        assert len(labels) == expected

    def test_sensor_values_within_meta_ranges(self, fault_run):
        out, _ = fault_run
        sensors = pd.read_parquet(out / "sensors.parquet")
        meta = json.loads((out / "meta.json").read_text())
        assert meta["pseudo_components"] == schema.PSEUDO_COMPONENTS
        for tag, m in meta["tags"].items():
            rng = m.get("expected_range")
            if rng is None:
                continue
            v = sensors.loc[sensors["tag"] == tag, "value"]
            assert v.min() >= rng[0] and v.max() <= rng[1], tag

    def test_sensor_fault_visible_in_data(self, fault_run):
        out, _ = fault_run
        sensors = pd.read_parquet(out / "sensors.parquet")
        faults = pd.read_csv(out / "faults.csv")
        row = faults[faults["fault_id"] == "F010"].iloc[0]  # SensorBias +3%*0.5
        v = sensors[sensors["tag"] == "REFORMER.REACTOR.T.01"]
        base = v[v["time_s"] < row["start_s"]]["value"].mean()
        during = v[(v["time_s"] >= row["start_s"])
                   & (v["time_s"] < row["end_s"])]["value"].mean()
        assert during > base * 1.005
