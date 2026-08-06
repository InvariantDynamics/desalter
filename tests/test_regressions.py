"""Regression tests for verifier-confirmed integration issues.

1. pandas 3 string-dtype tolerance in datalogger schema validation.
2. ValveStiction has a real plant effect via the FCC catalyst slide valve.
3. UtilityLoss has a real plant effect on the Hydrocracker.
"""
from __future__ import annotations

import math

import pandas as pd
import pytest

from refinery_sim import Simulation
from refinery_sim.core.stream import Stream
from refinery_sim.datalogger import schema
from refinery_sim.faults.library import UtilityLoss, ValveStiction
from refinery_sim.scenarios.loader import load_scenario
from refinery_sim.units.fcc import FluidCatCracker
from refinery_sim.units.hydrocracker import Hydrocracker

from pathlib import Path

SCEN = Path(__file__).parents[1] / "refinery_sim" / "scenarios"


# ------------------------------------------------------- pandas 3 dtypes
class TestPandas3DtypeTolerance:
    """pandas 3 infers string columns as ``str``/StringDtype, not ``object``."""

    def _sensors_df(self, str_dtype):
        return pd.DataFrame({
            "time_s": pd.Series([0.0, 60.0], dtype="float64"),
            "tag": pd.Series(["FCC.REACTOR.T.01", "FCC.REACTOR.T.01"], dtype=str_dtype),
            "value": pd.Series([780.0, 781.0], dtype="float64"),
            "unit_id": pd.Series(["FCC", "FCC"], dtype=str_dtype),
            "kind": pd.Series(["sensor", "sensor"], dtype=str_dtype),
        })

    def test_object_dtype_still_accepted(self):
        schema.validate_sensors(self._sensors_df(object))

    @pytest.mark.parametrize("str_dtype", ["string", "str"])
    def test_pandas3_string_dtype_accepted(self, str_dtype):
        try:
            dtype = pd.StringDtype() if str_dtype == "string" else str_dtype
            df = self._sensors_df(dtype)
        except (TypeError, ValueError):
            pytest.skip(f"dtype {str_dtype!r} unsupported by pandas {pd.__version__}")
        schema.validate_sensors(df)

    def test_wrong_numeric_dtype_still_rejected(self):
        df = self._sensors_df(object)
        df["value"] = df["value"].astype(object)
        with pytest.raises(ValueError):
            schema.validate_sensors(df)

    def test_fault_labels_string_dtype_accepted(self):
        df = pd.DataFrame({
            "time_s": pd.Series([0.0], dtype="float64"),
            "fault_id": pd.Series(["F1"], dtype=pd.StringDtype()),
            "unit": pd.Series(["FCC"], dtype=pd.StringDtype()),
            "fault_type": pd.Series(["Fouling"], dtype=pd.StringDtype()),
            "severity": pd.Series([0.5], dtype="float64"),
            "active": pd.Series([True], dtype="bool"),
        })
        schema.validate_fault_labels(df)


# ------------------------------------------------------- ValveStiction
class TestValveStictionPlantEffect:
    def _make_fcc(self):
        feed = Stream(flow=50.0, T=520.0, P=300.0, comp={"VGO": 1.0})
        u = FluidCatCracker("FCC", {"seed": 5})
        u.register_io({"feed": feed}, {})
        return u

    def test_cat_slide_valve_actuator_exists(self):
        u = self._make_fcc()
        assert u.set_actuator("CAT.V.01", 42.0)
        assert u.cat_valve_cmd == 42.0
        u.step(1.0, 0.0)
        assert "CAT.V.01" in u.actuators()

    def test_valve_position_modulates_conversion(self):
        u = self._make_fcc()
        for i in range(3000):
            u.step(1.0, float(i))
        conv_nominal = u.conv
        u.set_actuator("CAT.V.01", 10.0)  # nearly closed: starve catalyst flow
        for i in range(3000):
            u.step(1.0, 3000.0 + float(i))
        assert u.conv < 0.8 * conv_nominal

    def test_stiction_fault_sticks_valve(self):
        u = self._make_fcc()
        fault = ValveStiction(id="F003", unit="FCC", start=0.0, severity=0.5,
                              labels={"valve": "CAT.V.01"})
        u.apply_fault(fault)
        u.step(1.0, 0.0)
        assert u.cat_valve.stiction == pytest.approx(5.0)
        pos0 = u.cat_valve.position
        # command within the 5% deadband: valve must not move
        u.set_actuator("CAT.V.01", pos0 + 3.0)
        for i in range(60):
            u.step(1.0, float(i + 1))
        assert u.cat_valve.position == pytest.approx(pos0)
        # command beyond the deadband: valve breaks free and moves
        u.set_actuator("CAT.V.01", pos0 + 20.0)
        for i in range(600):
            u.step(1.0, float(i + 61))
        assert u.cat_valve.position > pos0 + 5.0
        # clearing the fault restores free movement
        u.clear_fault("F003")
        u.step(1.0, 700.0)
        assert u.cat_valve.stiction == 0.0

    def test_stiction_visible_in_simulated_conv_tag(self):
        """Closed-loop run: stiction window shows larger conversion excursions
        than a fault-free window (stick-slip limit cycle)."""
        cfg = load_scenario(SCEN / "normal_72h.yaml")
        sim = Simulation(cfg)
        for _ in range(3600):  # settle the fcc_conv_cc loop
            sim.step()
        fcc = sim.units["FCC"]

        def window_conv_excursion(steps):
            vals = []
            for i in range(steps):
                sim.step()
                vals.append(fcc.conv)
            return max(vals) - min(vals)

        base = window_conv_excursion(3600)
        fcc.apply_fault(ValveStiction(id="F003", unit="FCC", start=0.0,
                                      severity=1.0,
                                      labels={"valve": "CAT.V.01"}))
        stuck = window_conv_excursion(3600)
        assert stuck > 1.5 * base
        assert stuck > 0.005  # absolute, well above sensor noise


# ------------------------------------------------------- UtilityLoss
class TestHydrocrackerUtilityLoss:
    def _make_hc(self):
        feed = Stream(flow=30.0, T=600.0, P=8000.0, comp={"VGO": 1.0})
        # near-stoichiometric H2 (ratio 0.03 vs required 0.025) so a capacity
        # cut of 40% pushes the unit below the required ratio
        h2 = Stream(flow=0.9, T=400.0, P=8000.0, comp={"H2": 1.0})
        u = Hydrocracker("HC", {"seed": 6})
        u.register_io({"feed": feed, "h2": h2}, {})
        return u

    def _settled_conv(self, u, steps=3000, t0=0.0):
        for i in range(steps):
            u.step(1.0, t0 + float(i))
        return u.conv

    def test_utility_loss_drops_conversion(self):
        u = self._make_hc()
        conv_normal = self._settled_conv(u)
        assert u.h2_capacity == pytest.approx(1.0)
        u.apply_fault(UtilityLoss(id="F008", unit="HYDROCRACKER", start=0.0,
                                  severity=0.6, labels={"utility": "steam"}))
        conv_fault = self._settled_conv(u, steps=9000)
        assert u.h2_capacity == pytest.approx(0.4, abs=0.01)
        assert conv_fault < 0.6 * conv_normal

    def test_first_order_recovery_after_clear(self):
        u = self._make_hc()
        self._settled_conv(u)
        u.apply_fault(UtilityLoss(id="F008", unit="HYDROCRACKER", start=0.0,
                                  severity=0.6, labels={"utility": "steam"}))
        self._settled_conv(u, steps=9000, t0=3000.0)
        cap_fault = u.h2_capacity
        assert cap_fault == pytest.approx(0.4, abs=0.01)
        u.clear_fault("F008")
        # one tau after clearing: ~63% recovered toward 1.0
        for i in range(int(u.tau_util)):
            u.step(1.0, 8000.0 + float(i))
        expected = cap_fault + (1.0 - cap_fault) * (1.0 - math.exp(-1.0))
        assert u.h2_capacity == pytest.approx(expected, abs=0.05)
        self._settled_conv(u, steps=9000, t0=12000.0)
        assert u.h2_capacity == pytest.approx(1.0, abs=0.01)

    def test_severity_zero_is_noop(self):
        u = self._make_hc()
        conv_normal = self._settled_conv(u)
        u.apply_fault(UtilityLoss(id="F008", unit="HYDROCRACKER", start=0.0,
                                  severity=0.0, labels={"utility": "steam"}))
        conv_after = self._settled_conv(u)
        assert conv_after == pytest.approx(conv_normal, rel=1e-3)
