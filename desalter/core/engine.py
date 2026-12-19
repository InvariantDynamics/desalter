"""Simulation engine: fixed-dt loop, topological unit ordering, recycle lag (SPEC §3.4).

Config handling
---------------
``Simulation(config)`` accepts either
- a ``scenarios.loader.ScenarioConfig`` (pydantic; fields ``duration_s``,
  ``feed``, ``topology`` 4-tuples, ``control_loops``, ``faults``), or
- a plain dict in the engine-native shape (``duration``, ``feeds``,
  ``units`` list, ``streams`` list of {"from","to"} dicts).

ScenarioConfig is normalized to the engine shape by :func:`normalize_config`.

Integration
-----------
- Logging: the engine drives ``datalogger.logger.BufferedLogger``
  (``log_sensors`` / ``log_composition`` / ``log_fault_event`` /
  ``log_fault_labels`` / ``flush``). If no buffered logger is available the
  engine falls back to its own minimal dataset writer.
- Control: ``control_loops`` config entries are wrapped in
  ``control.loop.ControlLoop`` (PID -> ``UnitBase.set_actuator``). Objects that
  already expose a callable ``step``/``update`` are used as-is.
- Faults: Fault objects are scheduled with ``faults.scheduler.Scheduler``;
  every inject is recorded to faults.csv and active faults are labelled each
  sample. Plain-dict fault specs use a simple time-window path.
"""
from __future__ import annotations

import copy
import json
import time as _time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .stream import Stream


def _cfg(config: Any, key: str, default: Any = None) -> Any:
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _as_dict(obj: Any) -> dict:
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return dict(vars(obj))


def normalize_config(config: Any) -> dict:
    """Normalize a ScenarioConfig (or dict) into the engine-native dict shape."""
    if isinstance(config, dict):
        return dict(config)

    feeds: dict[str, dict] = {}
    feed = getattr(config, "feed", None)
    if feed is not None:
        feeds["FEED"] = _as_dict(feed)
    for name, fspec in (getattr(config, "extra_feeds", None) or {}).items():
        feeds[str(name)] = _as_dict(fspec)

    units: list[dict] = []
    raw_units = getattr(config, "units", None) or {}
    if isinstance(raw_units, dict):
        for name, uspec in raw_units.items():
            uspec = _as_dict(uspec)
            units.append({"type": uspec.get("type"), "name": name,
                          "params": uspec.get("params", {}) or {}})
    else:
        units = list(raw_units)

    streams: list[Any] = []
    for edge in (getattr(config, "topology", None) or []):
        su, sp, du, dp = edge
        streams.append({"from": f"{su}.{sp}", "to": f"{du}.{dp}"})
    streams.extend(getattr(config, "streams", None) or [])

    faults = [f.to_fault() if callable(getattr(f, "to_fault", None)) else f
              for f in (getattr(config, "faults", None) or [])]

    return {
        "name": getattr(config, "name", "scenario"),
        "dt": getattr(config, "dt", 1.0),
        "duration": getattr(config, "duration_s", getattr(config, "duration", 3600.0)),
        "sample_every": getattr(config, "sample_every", 60),
        "seed": getattr(config, "seed", 42),
        "out_dir": getattr(config, "out_dir", "runs/out"),
        "feeds": feeds,
        "units": units,
        "streams": streams,
        "control_loops": list(getattr(config, "control_loops", None) or []),
        "faults": faults,
        "solver": _cfg(config, "solver", None) or getattr(config, "solver", None) or {},
        "run_config": config.model_dump() if hasattr(config, "model_dump") else {},
    }


@dataclass
class RunResult:
    out_dir: str
    files: dict[str, str] = field(default_factory=dict)
    history: pd.DataFrame | None = None      # long-format sensor samples
    compositions: pd.DataFrame | None = None
    faults: pd.DataFrame | None = None
    wall_time_s: float = 0.0


class Simulation:
    def __init__(self, config: Any):
        self.config = normalize_config(config)
        self.dt = float(_cfg(self.config, "dt", 1.0))
        self.duration = float(_cfg(self.config, "duration", 3600.0))
        self.sample_every = int(_cfg(self.config, "sample_every", 60))
        self.out_dir = str(_cfg(self.config, "out_dir", "run"))
        self.t = 0.0

        self.units: dict[str, Any] = {}
        self.edges: list[tuple[str, str, str, str]] = []  # (src_unit, src_port, dst_unit, dst_port)
        self.feed_specs: dict[str, dict] = {}
        self.feed_edges: list[tuple[str, str, str]] = []  # (feed_name, dst_unit, dst_port)
        self.fault_log: list[dict] = []
        self._active_fault_ids: set[str] = set()

        self._build()
        self.scheduler = self._build_scheduler()
        self.control_loops = self._build_control_loops()
        self.logger = self._build_logger()
        self._build_solver()

    # ------------------------------------------------------------------ solver
    def _build_solver(self) -> None:
        """Solver options. Default ("lagged") is exactly the historic behavior:
        all inputs resolve from previous-step outputs, one Picard lag on
        recycles. "instant" propagates each unit's inputs from current-step
        upstream outputs and can iterate recycles to convergence.

        solver = {"propagation": "lagged"|"instant",
                  "recycle": {"method": "lag"|"fixed"|"wegstein",
                              "tol": 1e-8, "max_iter": 50}}
        """
        solver = _cfg(self.config, "solver", {}) or {}
        self._propagation = str(_cfg(solver, "propagation", "lagged")).lower()
        if self._propagation not in ("lagged", "instant"):
            raise ValueError(f"unknown solver propagation {self._propagation!r}")
        recycle = _cfg(solver, "recycle", {}) or {}
        self._recycle_method = str(_cfg(recycle, "method", "lag")).lower()
        if self._recycle_method not in ("lag", "fixed", "wegstein"):
            raise ValueError(f"unknown recycle method {self._recycle_method!r}")
        self._recycle_tol = float(_cfg(recycle, "tol", 1e-8))
        self._recycle_max_iter = int(_cfg(recycle, "max_iter", 50))
        self.last_recycle_iterations = 0
        self.last_recycle_residual = 0.0
        self._cycle_edges: list[tuple[str, str, str, str]] = []
        self._cycle_units: set[str] = set()
        if self._propagation == "instant":
            self._compute_cycles()

    def _compute_cycles(self) -> None:
        """Tear edges = edges whose destination can reach their source.
        Cycle units = units lying on any cycle (u reachable from u)."""
        adj: dict[str, set[str]] = {n: set() for n in self.units}
        for su, _, du, _ in self.edges:
            adj[su].add(du)
        reach: dict[str, set[str]] = {n: set() for n in adj}
        for n in adj:
            stack, seen = [n], set()
            while stack:
                cur = stack.pop()
                for nxt in adj[cur]:
                    if nxt not in seen:
                        seen.add(nxt)
                        reach[n].add(nxt)
                        stack.append(nxt)
        self._cycle_edges = [e for e in self.edges if e[2] in reach.get(e[0], ())]
        self._cycle_units = {n for n in adj if n in reach[n]}

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        from desalter.units import UNIT_TYPES  # local import keeps core standalone

        for uspec in _cfg(self.config, "units", []) or []:
            utype = _cfg(uspec, "type")
            name = _cfg(uspec, "name", utype)
            params = _cfg(uspec, "params", {}) or {}
            cls = UNIT_TYPES[str(utype).lower()]
            self.units[name] = cls(name, params)

        for feed_name, fspec in (_cfg(self.config, "feeds", {}) or {}).items():
            self.feed_specs[feed_name] = dict(fspec)

        streams = _cfg(self.config, "streams", []) or []
        port_inputs: dict[str, dict[str, Stream]] = {n: {} for n in self.units}
        port_outputs: dict[str, dict[str, Stream]] = {n: {} for n in self.units}
        for edge in streams:
            src = _cfg(edge, "from") or _cfg(edge, "src")
            dst = _cfg(edge, "to") or _cfg(edge, "dst")
            su, sp = self._split_ref(src)
            du, dp = self._split_ref(dst)
            if su in self.feed_specs:
                self.feed_edges.append((su, du, dp))
                continue
            self.edges.append((su, sp, du, dp))
            port_outputs.setdefault(su, {}).setdefault(sp, Stream())
            port_inputs.setdefault(du, {}).setdefault(dp, Stream())
        for n, unit in self.units.items():
            unit.register_io(port_inputs.get(n, {}), port_outputs.get(n, {}))

        self.order = self._topo_order()

    def _build_scheduler(self) -> Any:
        """Build a faults Scheduler when config faults are Fault objects."""
        raw = _cfg(self.config, "faults", None)
        if not raw:
            return None
        if callable(getattr(raw, "update", None)):  # already a scheduler
            return raw
        try:
            from desalter.faults.library import Fault
            from desalter.faults.scheduler import Scheduler
        except Exception:  # pragma: no cover - faults half unavailable
            return None
        if all(isinstance(f, Fault) for f in raw):
            return Scheduler(list(raw), dt=self.dt)
        return None  # legacy dict fault specs handled stepwise

    def _build_control_loops(self) -> list[Any]:
        from desalter.control.loop import ControlLoop

        loops: list[Any] = []
        for loop in _cfg(self.config, "control_loops", []) or []:
            if callable(getattr(loop, "step", None)) or callable(getattr(loop, "update", None)):
                loops.append(loop)  # already a controller-like object
            elif _cfg(loop, "measurement") is not None and _cfg(loop, "actuator") is not None:
                loops.append(ControlLoop(loop))
        return loops

    def _build_logger(self) -> Any:
        logger = _cfg(self.config, "logger", None)
        if logger is not None:
            return logger
        try:
            from desalter.datalogger.logger import BufferedLogger
        except Exception:  # pragma: no cover - datalogger half unavailable
            return None
        run_config = _cfg(self.config, "run_config", {}) or {}
        if not run_config:
            run_config = {"name": _cfg(self.config, "name", "scenario")}
        return BufferedLogger(out_dir=self.out_dir, run_config=run_config,
                              dt=self.dt, sample_every=self.sample_every)

    @staticmethod
    def _split_ref(ref: str) -> tuple[str, str]:
        parts = str(ref).split(".")
        return parts[0], parts[1] if len(parts) > 1 else "in"

    def _topo_order(self) -> list[str]:
        """Kahn's algorithm; cycle edges (recycles) are broken — the upstream
        unit's previous-step output is reused (one Picard lag, SPEC §3.4)."""
        indeg = {n: 0 for n in self.units}
        adj: dict[str, list[str]] = {n: [] for n in self.units}
        for su, _, du, _ in self.edges:
            if su == du:
                continue
            adj[su].append(du)
            indeg[du] += 1
        queue = sorted([n for n, d in indeg.items() if d == 0])
        order: list[str] = []
        while queue:
            n = queue.pop(0)
            order.append(n)
            for m in sorted(adj[n]):
                indeg[m] -= 1
                if indeg[m] == 0:
                    queue.append(m)
        leftover = [n for n in self.units if n not in order]
        # units inside recycle loops keep their relative order deterministic
        order.extend(sorted(leftover))
        return order

    # ------------------------------------------------------------------ hooks
    def feed_multiplier(self, unit: Any) -> float:
        """Public accessor for the feed-side flow multiplier rule."""
        return self._feed_multiplier(unit)

    @staticmethod
    def _feed_multiplier(unit: Any) -> float:
        """Feed-side multiplier from the unit's feed valve and active
        flow-affecting faults (PumpTrip flow_multiplier, FeedChange flow_factor)."""
        m = 1.0
        valve = getattr(unit, "feed_valve", None)
        if valve is not None:
            m *= max(0.0, min(1.0, float(valve) / 100.0))
        for f in getattr(unit, "active_faults", []) or []:
            effect = getattr(f, "effect", None)
            if not isinstance(effect, dict):
                continue
            if "flow_multiplier" in effect:
                m *= float(effect["flow_multiplier"])
            if "flow_factor" in effect:
                m *= float(effect["flow_factor"])
        return m

    def _resolve_inputs(self) -> None:
        """Wire current stream objects into unit input ports (lagged mode).

        Identical to resolving every unit in order; kept as the default path.
        """
        for uname in self.order:
            self._resolve_unit_inputs(uname)

    def _resolve_unit_inputs(self, uname: str,
                             tears: dict[tuple[str, str, str, str], Stream] | None = None
                             ) -> None:
        """Resolve one unit's inputs from current upstream outputs.

        Multiple edges into the same port are mixed (mass-weighted) in edge
        order, and feed-spec streams are scaled by the destination unit's feed
        multiplier. ``tears`` overrides the source stream for recycle edges
        during recycle iteration.
        """
        port_streams: dict[str, list[Stream]] = {}
        for su, sp, du, dp in self.edges:
            if du != uname:
                continue
            if tears is not None and (su, sp, du, dp) in tears:
                s = tears[(su, sp, du, dp)]
            else:
                s = self.units[su].outputs.get(sp)
            if s is not None:
                port_streams.setdefault(dp, []).append(s)
        unit = self.units[uname]
        for dp, ss in port_streams.items():
            acc = ss[0]
            for s in ss[1:]:
                acc = acc.mix(s)
            unit.inputs[dp] = acc
        for fname, du, dp in self.feed_edges:
            if du != uname:
                continue
            spec = self.feed_specs[fname]
            mult = self._feed_multiplier(unit)
            unit.inputs[dp] = Stream(
                flow=spec.get("flow", 0.0) * mult,
                T=spec.get("T", 298.15),
                P=spec.get("P", 101.325),
                comp=dict(spec.get("comp", {"RESID": 1.0})),
            )

    def _update_controllers(self) -> None:
        for loop in self.control_loops:
            fn = getattr(loop, "step", None) or getattr(loop, "update", None)
            if not callable(fn):
                continue
            for kwargs in ({"dt": self.dt, "t": self.t, "sim": self},
                           {"dt": self.dt, "t": self.t},
                           {}):
                try:
                    fn(**kwargs)
                    break
                except TypeError:
                    continue

    def _update_faults(self) -> None:
        if self.scheduler is not None:
            for action, fault in self.scheduler.events(self.t):
                unit = self.units.get(getattr(fault, "unit", None))
                if action == "inject":
                    if unit is not None:
                        unit.apply_fault(fault)
                    self._record_fault_event(fault, "inject")
                else:
                    if unit is not None:
                        unit.clear_fault(fault.id)
                    self._record_fault_event(fault, "clear")
            return
        self._update_faults_legacy()

    def _record_fault_event(self, fault: Any, event: str) -> None:
        fid = getattr(fault, "id", "?")
        ftype = getattr(fault, "fault_type", "unknown")
        uname = getattr(fault, "unit", "?")
        start = float(getattr(fault, "start", 0.0) or 0.0)
        end = getattr(fault, "end", None)
        severity = float(getattr(fault, "severity", 1.0))
        description = getattr(fault, "description", "") or ""
        self.fault_log.append({"fault_id": fid, "fault_type": ftype, "unit": uname,
                               "start_s": start,
                               "end_s": float(end) if end is not None else "",
                               "severity": severity, "event": event, "t_s": self.t})
        # faults.csv holds one row per fault window (SPEC §6) — log on inject.
        if event == "inject" and self.logger is not None and \
                callable(getattr(self.logger, "log_fault_event", None)):
            self.logger.log_fault_event(fid, ftype, uname, start,
                                        float(end) if end is not None else None,
                                        severity, description)

    def _active_faults(self) -> list[Any]:
        if self.scheduler is not None:
            return list(self.scheduler.active_faults(self.t))
        return []

    def _update_faults_legacy(self) -> None:
        """Time-window fault handling for plain-dict/namespace fault specs."""
        import types
        for fault in _cfg(self.config, "faults", []) or []:
            if isinstance(fault, dict):
                fault = types.SimpleNamespace(**fault)
            fid = getattr(fault, "id", None)
            ftype = getattr(fault, "fault_type", "unknown")
            uname = getattr(fault, "unit", None)
            start = getattr(fault, "start", None)
            end = getattr(fault, "end", None)
            unit = self.units.get(uname)
            if unit is None:
                continue
            active_window = (start is None or self.t >= start) and (end is None or self.t < end)
            if active_window and fid not in self._active_fault_ids:
                unit.apply_fault(fault)
                self._active_fault_ids.add(fid)
                self._record_fault_event(fault, "inject")
            elif not active_window and fid in self._active_fault_ids:
                unit.clear_fault(fid)
                self._active_fault_ids.discard(fid)
                self._record_fault_event(fault, "clear")

    # ------------------------------------------------------------------ logging
    @staticmethod
    def _kind(suffix: str, default: str) -> str:
        return "setpoint" if ".SP." in f".{suffix}" else default

    def _sample(self) -> tuple[list[dict], list[dict]]:
        srecs: list[dict] = []
        crecs: list[dict] = []
        readings: dict[str, tuple[float, str, str]] = {}
        for uname in self.order:
            unit = self.units[uname]
            for suffix, val in unit.sensors().items():
                v = float(val)
                srecs.append({"time_s": self.t, "tag": f"{uname}.{suffix}", "value": v,
                              "unit_id": uname, "kind": "sensor"})
                readings[f"{uname}.{suffix}"] = (v, uname, "sensor")
            for suffix, val in unit.actuators().items():
                v = float(val)
                kind = self._kind(suffix, "actuator")
                srecs.append({"time_s": self.t, "tag": f"{uname}.{suffix}", "value": v,
                              "unit_id": uname, "kind": kind})
                readings[f"{uname}.{suffix}"] = (v, uname, kind)
        for uname in self.order:
            for port, s in self.units[uname].outputs.items():
                sid = f"{uname}.{port}"
                for comp_name, frac in s.comp.items():
                    crecs.append({"time_s": self.t, "stream_id": sid,
                                  "component": comp_name, "mass_frac": float(frac)})
        logger = self.logger
        if logger is not None and callable(getattr(logger, "log_sensors", None)):
            logger.log_sensors(self.t, readings)
            for uname in self.order:
                for port, s in self.units[uname].outputs.items():
                    if s.comp:
                        logger.log_composition(self.t, f"{uname}.{port}", dict(s.comp))
            if callable(getattr(logger, "log_fault_labels", None)):
                logger.log_fault_labels(self.t, self._active_faults())
        elif logger is not None and callable(getattr(logger, "log", None)):
            logger.log(self.t, srecs, crecs)
        return srecs, crecs

    # ------------------------------------------------------------------ run
    def step(self) -> None:
        if self._propagation == "instant":
            self._update_controllers()
            self._update_faults()
            self._step_instant()
        else:
            self._resolve_inputs()
            self._update_controllers()
            self._update_faults()
            for uname in self.order:
                unit = self.units[uname]
                unit._last_t = self.t  # lets sensors() apply time-dependent fault effects
                unit.step(self.dt, self.t)
        self.t += self.dt

    def _step_unit(self, uname: str) -> None:
        unit = self.units[uname]
        unit._last_t = self.t
        unit.step(self.dt, self.t)

    def _step_instant(self) -> None:
        """Forward units consume current-step upstream outputs; cycle units are
        handled by the recycle solver."""
        for uname in self.order:
            if uname in self._cycle_units:
                continue
            self._resolve_unit_inputs(uname)
            self._step_unit(uname)
        self._converge_recycles()

    # ------------------------------------------------------------------ recycles
    @staticmethod
    def _snapshot(unit: Any) -> dict:
        """State for recycle iteration: everything except wiring and rng.
        Restored per iteration so stepping during convergence does not
        double-integrate unit dynamics."""
        return {k: copy.deepcopy(v) for k, v in vars(unit).items()
                if k not in ("inputs", "outputs", "rng")}

    @staticmethod
    def _restore(unit: Any, snap: dict) -> None:
        for k, v in snap.items():
            setattr(unit, k, copy.deepcopy(v))

    @staticmethod
    def _stream_vector(s: Stream, keys: tuple[str, ...]) -> np.ndarray:
        return np.array([s.flow, s.T, s.P,
                         *[s.comp.get(k, 0.0) for k in keys]], dtype=float)

    @staticmethod
    def _vector_stream(keys: tuple[str, ...], v: np.ndarray) -> Stream:
        return Stream(flow=max(0.0, float(v[0])), T=max(1.0, float(v[1])),
                      P=max(1e-6, float(v[2])),
                      comp={k: max(0.0, float(x)) for k, x in zip(keys, v[3:])})

    @staticmethod
    def _union_keys(*streams: Stream) -> tuple[str, ...]:
        keys: set[str] = set()
        for s in streams:
            keys.update(s.comp)
        return tuple(sorted(keys))

    def _converge_recycles(self) -> None:
        self.last_recycle_iterations = 0
        self.last_recycle_residual = 0.0
        if not self._cycle_units:
            return
        if self._recycle_method == "lag":
            # One Gauss-Seidel sweep: cycle units consume current outputs
            # (tear edges therefore carry up to one step of lag).
            for uname in self.order:
                if uname in self._cycle_units:
                    self._resolve_unit_inputs(uname)
                    self._step_unit(uname)
            return

        snapshots = {n: self._snapshot(self.units[n]) for n in self._cycle_units}
        tear_keys: dict[tuple, tuple[str, ...]] = {}
        tear_use: dict[tuple, Stream] = {}
        for e in self._cycle_edges:
            current = self.units[e[0]].outputs.get(e[1], Stream())
            tear_keys[e] = self._union_keys(current)
            tear_use[e] = current.copy()
        history: dict[tuple, tuple[tuple[str, ...], np.ndarray, np.ndarray]] = {}

        residual = float("inf")
        iteration = 0
        while iteration < self._recycle_max_iter:
            iteration += 1
            for n, snap in snapshots.items():
                self._restore(self.units[n], snap)
            for uname in self.order:
                if uname not in self._cycle_units:
                    continue
                self._resolve_unit_inputs(uname, tears=tear_use)
                self._step_unit(uname)
            residual = 0.0
            new_tears: dict[tuple, Stream] = {}
            for e in self._cycle_edges:
                produced = self.units[e[0]].outputs.get(e[1], Stream())
                keys = self._union_keys(produced, tear_use[e])
                g = self._stream_vector(produced, keys)
                x = self._stream_vector(tear_use[e], keys)
                denom = np.maximum(np.abs(g), 1e-9)
                residual = max(residual, float(np.max(np.abs(g - x) / denom)))
                if (self._recycle_method == "wegstein" and e in history
                        and history[e][0] == keys):
                    _, x_prev, g_prev = history[e]
                    with np.errstate(divide="ignore", invalid="ignore"):
                        s = np.where(np.abs(x - x_prev) > 1e-30,
                                     (g - g_prev) / np.where(np.abs(x - x_prev) > 1e-30, x - x_prev, 1.0),
                                     0.0)
                    s = np.clip(s, -5.0, 0.0)
                    q = np.where(np.abs(s - 1.0) > 1e-12, s / (s - 1.0), 0.5)
                    updated = q * x + (1.0 - q) * g
                else:
                    updated = g
                history[e] = (keys, x, g)
                new_tears[e] = self._vector_stream(keys, updated)
            tear_use = new_tears
            if residual <= self._recycle_tol:
                break
        self.last_recycle_iterations = iteration
        self.last_recycle_residual = residual
        # Final pass with the converged tears so unit state matches the
        # converged streams.
        for n, snap in snapshots.items():
            self._restore(self.units[n], snap)
        for uname in self.order:
            if uname not in self._cycle_units:
                continue
            self._resolve_unit_inputs(uname, tears=tear_use)
            self._step_unit(uname)

    def run(self) -> RunResult:
        t0 = _time.time()
        n_steps = int(round(self.duration / self.dt))
        srecs_all: list[dict] = []
        crecs_all: list[dict] = []
        for i in range(n_steps):
            self.step()
            if (i + 1) % self.sample_every == 0 or i == n_steps - 1:
                s, c = self._sample()
                srecs_all.extend(s)
                crecs_all.extend(c)

        hist = pd.DataFrame(srecs_all)
        comps = pd.DataFrame(crecs_all)
        faults = pd.DataFrame(self.fault_log,
                              columns=["fault_id", "fault_type", "unit", "start_s",
                                       "end_s", "severity", "event", "t_s"])

        files: dict[str, str] = {}
        logger = self.logger
        if logger is not None and callable(getattr(logger, "flush", None)):
            res = logger.flush()
            files.update({k: str(v) for k, v in res.items()})
        elif logger is not None and callable(getattr(logger, "finalize", None)):
            res = logger.finalize(self.out_dir)
            if isinstance(res, dict):
                files.update({k: str(v) for k, v in res.items()})
        else:
            files = self._write_fallback_dataset(hist, comps, faults)

        return RunResult(out_dir=self.out_dir, files=files, history=hist,
                         compositions=comps, faults=faults, wall_time_s=_time.time() - t0)

    def _write_fallback_dataset(self, hist: pd.DataFrame, comps: pd.DataFrame,
                                faults: pd.DataFrame) -> dict[str, str]:
        out = Path(self.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        files: dict[str, str] = {}
        if not hist.empty:
            p = out / "sensors.parquet"
            hist.to_parquet(p, index=False)
            files["sensors"] = str(p)
        if not comps.empty:
            p = out / "compositions.parquet"
            comps.to_parquet(p, index=False)
            files["compositions"] = str(p)
        p = out / "faults.csv"
        faults.to_csv(p, index=False)
        files["faults"] = str(p)
        meta = {"dt": self.dt, "duration": self.duration, "sample_every": self.sample_every,
                "units": {n: sorted(set(u.sensors()) | set(u.actuators()))
                          for n, u in self.units.items()},
                "package": "desalter", "version": "0.1.0"}
        p = out / "meta.json"
        p.write_text(json.dumps(meta, indent=2))
        files["meta"] = str(p)
        return files

    # ------------------------------------------------------------------ balance
    def boundary_flows(self) -> tuple[float, float]:
        """(total feed kg/s, total unconnected-output kg/s) at current state.

        Feed flows include the destination units' feed multipliers (feed valve
        and flow-affecting faults) so closure reflects actual throughput.
        """
        feed = 0.0
        for fname, du, _ in self.feed_edges:
            spec = self.feed_specs[fname]
            feed += spec.get("flow", 0.0) * self._feed_multiplier(self.units[du])
        connected = {(su, sp) for su, sp, _, _ in self.edges}
        out = 0.0
        for uname, unit in self.units.items():
            for port, s in unit.outputs.items():
                if (uname, port) not in connected:
                    out += s.flow
        return feed, out
