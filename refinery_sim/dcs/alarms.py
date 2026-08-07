"""Deterministic DCS alarm lifecycle with delay, deadband, and suppression."""
from __future__ import annotations

from dataclasses import dataclass

from ..integrations.contracts import make_event_id
from .contracts import (
    DcsAlarmDefinition,
    DcsAlarmDirection,
    DcsAlarmEvent,
    DcsAlarmState,
    DcsAlarmTransition,
    DcsTagSnapshot,
)


@dataclass
class _AlarmRuntime:
    state: DcsAlarmState = DcsAlarmState.NORMAL
    pending_since_s: float | None = None


class AlarmEngine:
    """Evaluate alarm definitions against coherent DCS tag snapshots."""

    def __init__(self, definitions: tuple[DcsAlarmDefinition, ...]):
        self.definitions = definitions
        self._definitions = {definition.alarm_id: definition for definition in definitions}
        self._runtime = {
            definition.alarm_id: _AlarmRuntime() for definition in definitions
        }

    def states(self) -> dict[str, str]:
        return {
            alarm_id: runtime.state.value
            for alarm_id, runtime in sorted(self._runtime.items())
        }

    def evaluate(self, snapshot: DcsTagSnapshot) -> tuple[DcsAlarmEvent, ...]:
        values = {sample.tag_id: sample.value for sample in snapshot.values}
        events: list[DcsAlarmEvent] = []
        for definition in self.definitions:
            runtime = self._runtime[definition.alarm_id]
            enabled = self._enabled(definition, values)
            if not enabled:
                runtime.pending_since_s = None
                if runtime.state != DcsAlarmState.SUPPRESSED:
                    events.append(
                        self._transition(
                            definition,
                            runtime,
                            snapshot,
                            DcsAlarmTransition.SUPPRESS,
                            DcsAlarmState.SUPPRESSED,
                            self._numeric_value(values.get(definition.tag_id)),
                        )
                    )
                continue
            if runtime.state == DcsAlarmState.SUPPRESSED:
                events.append(
                    self._transition(
                        definition,
                        runtime,
                        snapshot,
                        DcsAlarmTransition.UNSUPPRESS,
                        DcsAlarmState.NORMAL,
                        self._numeric_value(values.get(definition.tag_id)),
                    )
                )

            value = self._numeric_value(values.get(definition.tag_id))
            if value is None:
                runtime.pending_since_s = None
                continue
            active = self._is_active(definition, value)
            returned = self._has_returned(definition, value)
            if runtime.state == DcsAlarmState.NORMAL:
                if active:
                    if runtime.pending_since_s is None:
                        runtime.pending_since_s = snapshot.sim_time_s
                    elapsed = snapshot.sim_time_s - runtime.pending_since_s
                    if elapsed >= definition.on_delay_s:
                        events.append(
                            self._transition(
                                definition,
                                runtime,
                                snapshot,
                                DcsAlarmTransition.ACTIVATE,
                                DcsAlarmState.ACTIVE_UNACKNOWLEDGED,
                                value,
                            )
                        )
                        runtime.pending_since_s = None
                else:
                    runtime.pending_since_s = None
            elif runtime.state in {
                DcsAlarmState.ACTIVE_UNACKNOWLEDGED,
                DcsAlarmState.ACTIVE_ACKNOWLEDGED,
            } and returned:
                target = (
                    DcsAlarmState.RETURNED_UNACKNOWLEDGED
                    if runtime.state == DcsAlarmState.ACTIVE_UNACKNOWLEDGED
                    else DcsAlarmState.NORMAL
                )
                events.append(
                    self._transition(
                        definition,
                        runtime,
                        snapshot,
                        DcsAlarmTransition.RETURN,
                        target,
                        value,
                    )
                )
            elif runtime.state == DcsAlarmState.RETURNED_UNACKNOWLEDGED and active:
                events.append(
                    self._transition(
                        definition,
                        runtime,
                        snapshot,
                        DcsAlarmTransition.ACTIVATE,
                        DcsAlarmState.ACTIVE_UNACKNOWLEDGED,
                        value,
                    )
                )
        return tuple(events)

    def acknowledge(
        self,
        alarm_id: str,
        snapshot: DcsTagSnapshot,
        actor_id: str,
    ) -> DcsAlarmEvent | None:
        definition = self._definitions[alarm_id]
        runtime = self._runtime[alarm_id]
        values = {sample.tag_id: sample.value for sample in snapshot.values}
        value = self._numeric_value(values.get(definition.tag_id))
        if runtime.state == DcsAlarmState.ACTIVE_UNACKNOWLEDGED:
            return self._transition(
                definition,
                runtime,
                snapshot,
                DcsAlarmTransition.ACKNOWLEDGE,
                DcsAlarmState.ACTIVE_ACKNOWLEDGED,
                value,
                actor_id=actor_id,
            )
        if runtime.state == DcsAlarmState.RETURNED_UNACKNOWLEDGED:
            return self._transition(
                definition,
                runtime,
                snapshot,
                DcsAlarmTransition.CLEAR,
                DcsAlarmState.NORMAL,
                value,
                actor_id=actor_id,
            )
        return None

    @staticmethod
    def _numeric_value(value: float | bool | str | None) -> float | None:
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            return float(value)
        return None

    @staticmethod
    def _enabled(
        definition: DcsAlarmDefinition,
        values: dict[str, float | bool | str],
    ) -> bool:
        if definition.enabled_when_tag_id is None:
            return True
        current = values.get(definition.enabled_when_tag_id)
        return bool(current) is definition.enabled_when_value

    @staticmethod
    def _is_active(definition: DcsAlarmDefinition, value: float) -> bool:
        if definition.direction in {
            DcsAlarmDirection.HIGH.value,
            DcsAlarmDirection.HIGH_HIGH.value,
        }:
            return value >= definition.threshold
        return value <= definition.threshold

    @staticmethod
    def _has_returned(definition: DcsAlarmDefinition, value: float) -> bool:
        if definition.direction in {
            DcsAlarmDirection.HIGH.value,
            DcsAlarmDirection.HIGH_HIGH.value,
        }:
            return value <= definition.threshold - definition.deadband
        return value >= definition.threshold + definition.deadband

    @staticmethod
    def _transition(
        definition: DcsAlarmDefinition,
        runtime: _AlarmRuntime,
        snapshot: DcsTagSnapshot,
        transition: DcsAlarmTransition,
        target: DcsAlarmState,
        value: float | None,
        *,
        actor_id: str | None = None,
    ) -> DcsAlarmEvent:
        previous = runtime.state
        runtime.state = target
        message = (
            f"{definition.display_name}: {transition.value} "
            f"({previous.value} -> {target.value})"
        )
        return DcsAlarmEvent(
            event_id=make_event_id(
                "dcs-alarm",
                definition.alarm_id,
                snapshot.sequence,
                transition.value,
                previous.value,
                target.value,
            ),
            alarm_id=definition.alarm_id,
            tag_id=definition.tag_id,
            source_snapshot_id=snapshot.snapshot_id,
            sequence=snapshot.sequence,
            observed_at=snapshot.observed_at,
            sim_time_s=snapshot.sim_time_s,
            transition=transition,
            from_state=previous,
            to_state=target,
            value=value,
            threshold=definition.threshold,
            priority=definition.priority,
            message=message,
            actor_id=actor_id,
        )
