"""Fault scheduler (SPEC §3.4/§2): time-based inject/clear of faults.

Engine contract (duck-typed):

    sched = Scheduler(faults)                # list[Fault]
    sched.active_faults(t) -> list[Fault]
    sched.events(t) -> list[tuple[str, Fault]]   # action in {"inject", "clear"}

``events(t)`` reports events whose trigger time falls in the half-open
interval (t - dt, t], matching a fixed-dt engine calling once per step.
Faults with ``end is None`` are never cleared.
"""
from __future__ import annotations

from .library import Fault


class Scheduler:
    """Injects and clears faults at scheduled times."""

    def __init__(self, faults: list[Fault], dt: float = 1.0) -> None:
        self.faults = sorted(faults, key=lambda f: (f.start, f.id))
        self.dt = float(dt) if dt > 0 else 1.0
        self._injected: set[str] = set()
        self._cleared: set[str] = set()

    def active_faults(self, t: float) -> list[Fault]:
        """Faults active at time t (deterministic, ignores event history)."""
        return [f for f in self.faults if f.is_active(t)]

    def events(self, t: float) -> list[tuple[str, Fault]]:
        """Events triggered in the window (t - dt, t].

        Each injection/clearing is reported exactly once across successive
        calls (stateful), so the engine can call every step without repeats.
        """
        out: list[tuple[str, Fault]] = []
        lo = t - self.dt
        for f in self.faults:
            if f.id not in self._injected and lo < f.start <= t:
                self._injected.add(f.id)
                out.append(("inject", f))
            if (
                f.end is not None
                and f.id not in self._cleared
                and lo < f.end <= t
            ):
                self._cleared.add(f.id)
                out.append(("clear", f))
        return out

    def reset(self) -> None:
        self._injected.clear()
        self._cleared.clear()
