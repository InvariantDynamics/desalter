"""Contract and lifecycle tests for the read-only DCS simulation layer."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from refinery_sim.dcs.alarms import AlarmEngine
from refinery_sim.dcs.contracts import (
    DcsAlarmDefinition,
    DcsAlarmDirection,
    DcsAlarmState,
    DcsAlarmTransition,
    DcsTagQuality,
    DcsTagSample,
    DcsTagSnapshot,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def snapshot(
    sequence: int,
    sim_time_s: float,
    value: float,
    *,
    running: bool = True,
) -> DcsTagSnapshot:
    observed_at = NOW + timedelta(seconds=sim_time_s)
    values = (
        DcsTagSample(
            tag_id="P101.TEST.PV",
            sequence=sequence,
            observed_at=observed_at,
            sim_time_s=sim_time_s,
            value=value,
            quality=DcsTagQuality.GOOD,
            source_observation_id=f"obs-pv-{sequence}",
        ),
        DcsTagSample(
            tag_id="P101.RUN_STS",
            sequence=sequence,
            observed_at=observed_at,
            sim_time_s=sim_time_s,
            value=running,
            quality=DcsTagQuality.GOOD,
            source_observation_id=f"obs-run-{sequence}",
        ),
    )
    return DcsTagSnapshot(
        snapshot_id=f"snapshot-{sequence}",
        sequence=sequence,
        observed_at=observed_at,
        sim_time_s=sim_time_s,
        values=values,
    )


def high_alarm(*, enabled_when_running: bool = False) -> DcsAlarmDefinition:
    return DcsAlarmDefinition(
        alarm_id="ALM.P101.TEST.HI",
        tag_id="P101.TEST.PV",
        display_name="P-101 test high",
        direction=DcsAlarmDirection.HIGH,
        threshold=10.0,
        priority=2,
        deadband=2.0,
        on_delay_s=60.0,
        enabled_when_tag_id="P101.RUN_STS" if enabled_when_running else None,
        operator_response="Inspect supporting observations.",
    )


def test_snapshot_rejects_incoherent_sample_sequence() -> None:
    coherent = snapshot(1, 0.0, 9.0)
    mismatched = coherent.values[0].model_copy(update={"sequence": 2})
    with pytest.raises(ValidationError, match="sample sequence"):
        DcsTagSnapshot(
            snapshot_id="incoherent",
            sequence=1,
            observed_at=coherent.observed_at,
            sim_time_s=0.0,
            values=(mismatched, coherent.values[1]),
        )


def test_alarm_requires_delay_and_deadband_before_return() -> None:
    engine = AlarmEngine((high_alarm(),))
    assert engine.evaluate(snapshot(1, 0.0, 11.0)) == ()
    assert engine.evaluate(snapshot(2, 30.0, 11.0)) == ()

    activated = engine.evaluate(snapshot(3, 60.0, 11.0))
    assert len(activated) == 1
    assert activated[0].transition == DcsAlarmTransition.ACTIVATE.value
    assert activated[0].to_state == DcsAlarmState.ACTIVE_UNACKNOWLEDGED.value

    acknowledged = engine.acknowledge(
        "ALM.P101.TEST.HI", snapshot(3, 60.0, 11.0), "operator-1"
    )
    assert acknowledged is not None
    assert acknowledged.transition == DcsAlarmTransition.ACKNOWLEDGE.value
    assert engine.evaluate(snapshot(4, 90.0, 9.0)) == ()

    returned = engine.evaluate(snapshot(5, 120.0, 8.0))
    assert len(returned) == 1
    assert returned[0].transition == DcsAlarmTransition.RETURN.value
    assert returned[0].to_state == DcsAlarmState.NORMAL.value


def test_unacknowledged_return_stays_latched_until_acknowledged() -> None:
    alarm = high_alarm().model_copy(update={"on_delay_s": 0.0})
    engine = AlarmEngine((alarm,))
    engine.evaluate(snapshot(1, 0.0, 11.0))

    returned = engine.evaluate(snapshot(2, 30.0, 8.0))
    assert returned[0].to_state == DcsAlarmState.RETURNED_UNACKNOWLEDGED.value
    cleared = engine.acknowledge(
        "ALM.P101.TEST.HI", snapshot(2, 30.0, 8.0), "operator-1"
    )
    assert cleared is not None
    assert cleared.transition == DcsAlarmTransition.CLEAR.value
    assert cleared.to_state == DcsAlarmState.NORMAL.value


def test_alarm_suppresses_and_unsuppresses_with_equipment_state() -> None:
    engine = AlarmEngine((high_alarm(enabled_when_running=True),))
    suppressed = engine.evaluate(snapshot(1, 0.0, 11.0, running=False))
    assert suppressed[0].transition == DcsAlarmTransition.SUPPRESS.value
    assert engine.states()["ALM.P101.TEST.HI"] == DcsAlarmState.SUPPRESSED.value

    unsuppressed = engine.evaluate(snapshot(2, 30.0, 9.0, running=True))
    assert unsuppressed[0].transition == DcsAlarmTransition.UNSUPPRESS.value
    assert engine.states()["ALM.P101.TEST.HI"] == DcsAlarmState.NORMAL.value
