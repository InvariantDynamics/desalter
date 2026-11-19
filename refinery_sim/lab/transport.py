"""Bounded HSP sender with persisted sequence and exact-byte retry.

Activation is explicit; credentials stay in the server process. An HSP receipt
confirms intake only, never Horizon projection or GPU inference completion.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from refinery_sim.integrations.adapters import build_sensor_envelope

ORIGIN = 'https://fly-orion-api-prod.fly.dev'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HSPFeed:
    def __init__(self, *, sensor_id: str, token: str, state_path: Path, batch_size: int = 100, origin: str = ORIGIN):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', sensor_id) or not token:
            raise ValueError('Explicit enrolled HSP sensor ID and token required')
        if not 1 <= batch_size <= 100:
            raise ValueError('HSP batch must contain from 1 to 100 values')
        if origin not in {ORIGIN, 'http://127.0.0.1:18090', 'http://fly-orion-api-prod.internal:8090'}:
            raise ValueError('Receiver must be the known Orion origin or the authenticated Fly loopback tunnel')
        self.origin = origin
        self.sensor_id, self._token = sensor_id, token
        self.state_path, self.batch_size = state_path, batch_size
        self.lock = Lock()
        self.status = 'configured'
        self.reason = 'Waiting for a generated scan'
        self.state = {'sensor_id': sensor_id, 'sequence': 1, 'accepted': 0, 'offset': 0, 'pending': None}
        if state_path.exists():
            self.state = json.loads(state_path.read_text())
            if self.state['sensor_id'] != sensor_id:
                raise ValueError('Feed state belongs to another sensor')
        self.opener = urllib.request.build_opener(NoRedirect())

    def _save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.state_path.parent, prefix='.feed-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(self.state, f, allow_nan=False, separators=(',', ':'), sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.state_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def prepare(self, snapshot):
        if self.state['pending'] is not None:
            return  # Never replace an unconfirmed sample with newer values.
        tags = snapshot['tags']
        start = self.state['offset'] % len(tags)
        rows = [tags[(start + i) % len(tags)] for i in range(min(len(tags), self.batch_size))]
        observed = datetime.now(UTC)
        envelope = build_sensor_envelope(
            tenant_id='tenant-invariant-internal', environment_id='staging',
            sensor_id=self.sensor_id, sequence=self.state['sequence'], observed_at=observed,
            readings={r['tag']: r['value'] for r in rows}, scope='refinery-laboratory',
            labels={'source_kind': 'simulator', 'evidence_class': 'synthetic',
                    'simulation_time_s': str(snapshot['time_s']), 'run_seed': str(snapshot['run_seed']),
                    'scan': str(snapshot['scan']), 'run_id': snapshot['run_id'],
                    'model_revision': 'refinery_sim.lumped.v1'},
        )
        payload = envelope.model_dump(mode='json', exclude_none=True)
        # Per-measurement engineering units and resource identity are preserved.
        by_tag = {r['tag']: r for r in rows}
        for observation in payload['telemetry_batch']['observations']:
            row = by_tag[observation['name']]
            observation['labels'].update({'unit_id': row['unit'], 'engineering_unit': row['uom'], 'kind': row['kind']})
        encoded = json.dumps(payload, allow_nan=False, sort_keys=True, separators=(',', ':'))
        if len(encoded.encode()) > 65536:
            raise ValueError('HSP envelope exceeds 64 KiB batch budget')
        self.state['attempts'] = 0
        self.state['pending'] = encoded
        self._save()  # Persist before any request can be sent.

    def deliver(self, snapshot):
        with self.lock:
            self.prepare(snapshot)
            if self.state.get('attempts', 0) >= 3:
                self.status = 'halted'
                self.reason = 'Three intake attempts unconfirmed; pending batch preserved for operator review'
                return
            self.state['attempts'] = self.state.get('attempts', 0) + 1
            self._save()
            raw = self.state['pending']
            pending = json.loads(raw)
            request = urllib.request.Request(
                f'{self.origin}/hsp/v1/sensors/{self.sensor_id}/ingest', data=raw.encode(),
                headers={'Content-Type': 'application/json', 'X-HSP-Sensor-Token': self._token}, method='POST',
            )
            try:
                with self.opener.open(request, timeout=5) as response:
                    if response.status != 202:
                        raise ValueError('HSP returned no intake receipt')
                    receipt = json.loads(response.read(65537))
                if (receipt.get('accepted') is not True or receipt.get('sensor_id') != self.sensor_id
                        or receipt.get('sequence') != self.state['sequence']
                        or receipt.get('envelope_type') != 'telemetry_batch'):
                    raise ValueError('HSP receipt does not match pending envelope')
            except (OSError, ValueError, urllib.error.HTTPError):
                self.status = 'unconfirmed'
                self.reason = 'Intake unconfirmed; exact pending batch retained for next bounded retry'
                return
            count = len(pending['telemetry_batch']['observations'])
            self.state['accepted'] += count
            self.state['sequence'] += 1
            self.state['offset'] += count
            self.state['pending'] = None
            self._save()
            self.status = 'intake-accepted'
            self.reason = 'HSP intake receipt verified; projection and inference are not yet confirmed'

    def view(self):
        with self.lock:
            return {'state': self.status, 'accepted': self.state['accepted'], 'reason': self.reason,
                    'batch_size': self.batch_size, 'receiver': self.origin, 'pending': self.state['pending'] is not None}
