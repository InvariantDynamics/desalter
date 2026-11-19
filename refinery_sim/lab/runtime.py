"""Caller-driven refinery laboratory using the existing process models.

Parallel trains are independent replicas, not additional validated physics.
Controls affect only this process. No network transport or equipment interface.
"""
from __future__ import annotations

import copy
import math
import time
from collections import deque
from pathlib import Path
from threading import RLock
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from refinery_sim.core.engine import Simulation, normalize_config
from refinery_sim.control.loop import ControlLoop
from refinery_sim.faults.library import FAULT_TYPES
from refinery_sim.scenarios.loader import load_scenario

SCENARIOS = {
    'baseline': ('Normal operation', None, 'CDU', {}),
    'pump-trip': ('Charge pump trip', 'PumpTrip', 'CDU', {}),
    'fouling': ('Cracker coil fouling', 'Fouling', 'STEAM_CRACKER', {}),
    'valve-stiction': ('FCC valve stiction', 'ValveStiction', 'FCC', {'valve': 'CAT.V.01'}),
    'sensor-drift': ('Furnace sensor drift', 'SensorDrift', 'CDU', {'tag': 'FURNACE.T.01', 'rate_per_hour': .3}),
    'sensor-bias': ('Feed meter bias', 'SensorBias', 'DIESEL_HT', {'tag': 'FEED.FLOW.01', 'bias_fraction': -.2}),
    'feed-change': ('Crude supply curtailment', 'FeedChange', 'CDU', {'flow_factor': .65}),
    'catalyst-decay': ('FCC catalyst decay', 'CatalystDecay', 'FCC', {'decay_rate_multiplier': 20}),
    'utility-loss': ('Hydrocracker utility loss', 'UtilityLoss', 'HYDROCRACKER', {'utility': 'steam'}),
}


class LabConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    trains: int = Field(default=64, ge=1, le=128)
    seed: int = Field(default=42, ge=0, le=2**31-1)
    speed: int = Field(default=10, ge=1, le=60)


class LabCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    action: str
    target: str = ''
    value: float | None = None


def engineering_unit(suffix: str) -> str:
    if '.T.' in suffix or '.SP.' in suffix and any(x in suffix for x in ('FURNACE', 'REACTOR', 'COIL', 'DRUM')):
        return 'K'
    if '.P.' in suffix:
        return 'kPa'
    if '.FLOW.' in suffix:
        return 'kg/s'
    if '.LEVEL.' in suffix:
        return '%'
    if '.PERIOD.' in suffix:
        return 's'
    if '.V.' in suffix or '.VALVE.' in suffix:
        return '%'
    return 'ratio'


class LabRuntime:
    def __init__(self, config: LabConfig):
        self.lock = RLock()
        self.config = config
        self.run_id = str(uuid4())
        self.running = False
        self.scan = 0
        self.generated = 0
        self.last_step_ms = 0.0
        self.scenario = 'baseline'
        self.events = deque(maxlen=120)
        self.history = deque(maxlen=180)
        base = normalize_config(load_scenario(Path(__file__).parents[1] / 'scenarios/normal_72h.yaml'))
        merged = {**base, 'units': [], 'streams': [], 'feeds': {}, 'control_loops': [], 'faults': [], 'logger': object()}
        for i in range(1, config.trains + 1):
            prefix = f'T{i:03d}_'
            for spec in base['units']:
                spec = copy.deepcopy(spec)
                spec['name'] = prefix + spec['name']
                spec['params']['seed'] = config.seed + i * 1000 + spec['params'].get('seed', 0)
                merged['units'].append(spec)
            for name, feed in base['feeds'].items():
                merged['feeds'][prefix + name] = copy.deepcopy(feed)
            for edge in base['streams']:
                merged['streams'].append({'from': prefix + edge['from'], 'to': prefix + edge['to']})
            for loop in base['control_loops']:
                spec = loop.model_dump() if hasattr(loop, 'model_dump') else dict(loop)
                merged['control_loops'].append(ControlLoop({**spec, 'name': prefix + spec['name'], 'unit': prefix + spec['unit']}))
        self.sim = Simulation(merged)
        self.all_loops = tuple(self.sim.control_loops)
        self.manual = set()
        self.rows = []
        self._sample()
        self._event('session', f'{config.trains} independent refinery trains · seed {config.seed}')

    def _event(self, kind, message):
        self.events.appendleft({'time_s': self.sim.t, 'kind': kind, 'message': message})

    def _sample(self):
        rows = []
        for name in self.sim.order:
            unit = self.sim.units[name]
            for kind, values in [('sensor', unit.sensors()), ('actuator', unit.actuators())]:
                for suffix, value in values.items():
                    if not math.isfinite(value):
                        raise ValueError(f'Non-finite measurement: {name}.{suffix}')
                    tag = f'{name}.{suffix}'
                    writable = suffix in getattr(unit, 'ACTUATOR_ATTRS', {}) and kind == 'actuator'
                    limits = self._limits(name, suffix) if writable else None
                    rows.append({'tag': tag, 'unit': name, 'train': name.split('_', 1)[0],
                                 'area': name.split('_', 1)[1], 'kind': 'setpoint' if '.SP.' in suffix else kind, 'value': value,
                                 'uom': engineering_unit(suffix), 'writable': writable,
                                 'limits': limits, 'mode': 'manual' if tag in self.manual else 'auto'})
        self.rows = rows
        self.scan += 1
        self.generated += len(rows)
        self.history.append({'time_s': self.sim.t, 'values': {r['tag']: r['value'] for r in rows if r['train'] == 'T001'}})

    def _limits(self, name, suffix):
        for loop in self.all_loops:
            if loop.unit_name == name and loop.actuator == suffix:
                return list(loop.pid.output_limits)
        if suffix == 'CATOIL.SP.01':
            return [0, 15]
        if 'RECOVERY' in suffix or 'RATIO' in suffix:
            return [0, 1]
        if engineering_unit(suffix) == 'K':
            return [250, 1500]
        return [0, 100]

    def advance(self, steps=None):
        with self.lock:
            t0 = time.perf_counter()
            for _ in range(self.config.speed if steps is None else steps):
                self.sim.step()
            self._sample()
            self.last_step_ms = round((time.perf_counter() - t0) * 1000, 2)

    def command(self, command: LabCommand):
        with self.lock:
            action, target, value = command.action, command.target, command.value
            if action in {'run', 'pause'}:
                self.running = action == 'run'
            elif action == 'step':
                if self.running:
                    raise ValueError('Pause before stepping')
                self.advance(1)
            elif action == 'speed':
                if value is None or not value.is_integer() or not 1 <= value <= 60:
                    raise ValueError('Speed must be an integer from 1 to 60')
                self.config = self.config.model_copy(update={'speed': int(value)})
            elif action in {'actuator', 'auto'}:
                row = next((r for r in self.rows if r['tag'] == target and r['writable']), None)
                if row is None:
                    raise ValueError('Unknown simulated actuator')
                name, suffix = target.split('.', 1)
                if action == 'actuator':
                    low, high = row['limits']
                    if value is None or not low <= value <= high:
                        raise ValueError(f'Command must be in [{low}, {high}]')
                    if not self.sim.units[name].set_actuator(suffix, value):
                        raise ValueError('Actuator rejected command')
                    self.manual.add(target)
                else:
                    self.manual.discard(target)
                self.sim.control_loops = [loop for loop in self.all_loops if f'{loop.unit_name}.{loop.actuator}' not in self.manual]
                self._sample()
            elif action == 'scenario':
                if target not in SCENARIOS:
                    raise ValueError('Unknown scenario')
                if value is None or not 0 <= value <= 1:
                    raise ValueError('Scenario severity must be in [0, 1]')
                label, fault, area, labels = SCENARIOS[target]
                # Scenario replaces only lab-injected faults, across every train.
                for name, unit in self.sim.units.items():
                    unit.clear_fault('lab-scenario')
                    if fault and name.endswith('_' + area):
                        unit.apply_fault(FAULT_TYPES[fault](id='lab-scenario', unit=name, start=self.sim.t,
                                                         severity=value, labels=dict(labels)))
                self.scenario = target
                self._event('scenario', f'{label} · severity {value:.0%} · all trains')
            else:
                raise ValueError('Unknown command')
            if action != 'scenario':
                self._event(action, f'{target} {value if value is not None else ""}'.strip())

    def snapshot(self):
        with self.lock:
            return {'schema_version': 'refinery.lab.scan.v1', 'source_kind': 'simulator',
                    'evidence_class': 'synthetic', 'run_id': self.run_id, 'run_seed': self.config.seed,
                    'running': self.running, 'time_s': self.sim.t, 'scan': self.scan,
                    'trains': self.config.trains, 'units': len(self.sim.units), 'speed': self.config.speed,
                    'tag_count': len(self.rows), 'actuator_count': sum(r['writable'] for r in self.rows),
                    'generated': self.generated, 'last_step_ms': self.last_step_ms,
                    'scenario': self.scenario, 'tags': self.rows, 'events': list(self.events),
                    'history': list(self.history), 'scenarios': [{'id': k, 'name': v[0]} for k, v in SCENARIOS.items()],
                    'transport': {'state': 'disconnected', 'accepted': 0, 'reason': 'Live receiver and producer binding not activated'},
                    'boundary': 'Controls affect this simulator only; no physical equipment transport'}
