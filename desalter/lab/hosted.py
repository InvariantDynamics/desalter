"""Hosted simulator service. Only the authenticated staging edge may call it."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from .runtime import LabCommand, LabConfig, LabRuntime
from .transport import HSPFeed

LOG = logging.getLogger(__name__)
ORIGIN = 'https://computer.invariantdynamics.io'


def authorized(headers, token: str) -> bool:
    return (
        hmac.compare_digest(headers.get('Authorization', ''), 'Bearer ' + token)
        and headers.get('X-Refinery-Tenant') == 'tenant-invariant-internal'
        and headers.get('X-Refinery-Environment') == 'staging'
        and bool(re.fullmatch(r'[A-Za-z0-9_.:@-]{1,160}', headers.get('X-Refinery-Actor', '')))
    )


def serve():
    token = os.environ.get('REFINERY_SERVER_TOKEN', '')
    if len(token) < 32:
        raise ValueError('Explicit staging-edge service credential required')
    lab = LabRuntime(LabConfig(trains=int(os.environ.get('REFINERY_TRAINS', '64'))))
    feed = HSPFeed(sensor_id=os.environ['REFINERY_HSP_SENSOR_ID'],
                   token=os.environ['REFINERY_HSP_SENSOR_TOKEN'],
                   state_path=Path(os.environ.get('REFINERY_FEED_STATE', '/data/hsp-feed-state.json')),
                   origin='http://fly-orion-api-prod.internal:8090')
    stop = Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, value):
            body = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
            self.send_response(status)
            for key, val in {'Content-Type': 'application/json', 'Content-Length': str(len(body)),
                             'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}.items():
                self.send_header(key, val)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if self.path == '/healthz':
                return self.reply(200, {'status': 'ready', 'simulation_only': True})
            if not authorized(self.headers, token):
                return self.reply(403, {'error': 'Staging edge identity required'})
            if self.path != '/api/state':
                return self.reply(404, {'error': 'Not found'})
            data = lab.snapshot()
            data['transport'] = feed.view()
            data['hosted'] = True
            data['shared_session'] = True
            return self.reply(200, data)

        def do_POST(self):
            if not authorized(self.headers, token) or self.headers.get('Origin') != ORIGIN:
                return self.reply(403, {'error': 'Authenticated staging command required'})
            if self.path != '/api/command':
                return self.reply(404, {'error': 'Not found'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096 or self.headers.get('Transfer-Encoding'):
                    raise ValueError('Invalid command size')
                command = LabCommand.model_validate_json(self.rfile.read(length))
                with lab.lock:
                    lab.command(command)
                    lab.events[0]['actor_id'] = self.headers['X-Refinery-Actor']
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            self.reply(200, {'accepted': True, 'scope': 'hosted-simulator-only'})

    def tick():
        while not stop.wait(1):
            if lab.running:
                try:
                    lab.advance()
                except Exception:
                    LOG.exception('Simulation paused after model failure')
                    with lab.lock:
                        lab.running = False
                        lab._event('error', 'Simulation paused; operator diagnostics available')

    def publish():
        while not stop.wait(2):
            if lab.running:
                try:
                    feed.deliver(lab.snapshot())
                except Exception:
                    LOG.exception('Intake sender halted')
                    return

    server = ThreadingHTTPServer(('0.0.0.0', int(os.environ.get('PORT', '8080'))), Handler)
    server.daemon_threads = True
    Thread(target=tick, daemon=True).start()
    Thread(target=publish, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    serve()
