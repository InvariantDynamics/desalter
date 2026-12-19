"""Loopback-only laboratory host. Commands require an exact same-origin request."""
from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from .runtime import LabCommand, LabConfig, LabRuntime

LOG = logging.getLogger(__name__)


def page(name: str, command_token: str) -> bytes:
    """Render one of the packaged lab pages with the command token bound."""
    return Path(__file__).with_name(name).read_text().replace('__COMMAND_TOKEN__', command_token).encode()


def serve(config: LabConfig, port: int = 8766, feed=None, feed_interval: float = 2.0):
    lab = LabRuntime(config)
    stop = Event()
    token = secrets.token_urlsafe(32)
    origin = f'http://127.0.0.1:{port}'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send(self, status, data, content_type='application/json'):
            body = json.dumps(data, allow_nan=False).encode() if content_type == 'application/json' else data
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return self.headers.get('Host') == f'127.0.0.1:{port}'

        def do_GET(self):
            if not self.valid_host():
                return self.send(403, {'error': 'Invalid host'})
            if self.path == '/':
                return self.send(200, page('console.html', token), 'text/html; charset=utf-8')
            if self.path == '/sheet':
                return self.send(200, page('cut_sheet.html', token), 'text/html; charset=utf-8')
            if self.path == '/api/state':
                data = lab.snapshot()
                if feed is not None:
                    data['transport'] = feed.view()
                return self.send(200, data)
            self.send(404, {'error': 'Not found'})

        def do_POST(self):
            if not self.valid_host() or self.headers.get('Origin') != origin or self.headers.get('X-Lab-Token') != token:
                return self.send(403, {'error': 'Same-origin lab command required'})
            if self.path != '/api/command':
                return self.send(404, {'error': 'Not found'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096 or self.headers.get('Transfer-Encoding'):
                    raise ValueError('Invalid command size')
                command = LabCommand.model_validate_json(self.rfile.read(length))
                lab.command(command)
            except ValueError as exc:
                return self.send(400, {'error': str(exc)})
            self.send(200, {'accepted': True, 'scope': 'local-simulator-only'})

    def tick():
        while not stop.wait(1):
            with lab.lock:
                if not lab.running:
                    continue
                try:
                    lab.advance()
                except Exception:
                    LOG.exception('Laboratory paused after simulation failure')
                    lab.running = False
                    lab._event('error', 'Simulation paused; inspect server diagnostics')

    def publish():
        while not stop.wait(feed_interval):
            if lab.running:
                try:
                    feed.deliver(lab.snapshot())
                except Exception:
                    LOG.exception('HSP sender stopped; inspect persisted pending batch')
                    return

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    if feed is not None:
        Thread(target=publish, daemon=True).start()
    Thread(target=tick, daemon=True).start()
    print(f'Refinery laboratory: {origin} · {len(lab.rows)} tags · {config.trains} trains', flush=True)
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trains', type=int, default=64)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--speed', type=int, default=10)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--feed', action='store_true', help='Enable bounded intake using an already enrolled HSP sensor')
    parser.add_argument('--feed-state', type=Path, default=Path('outputs/lab/hsp-feed-state.json'))
    parser.add_argument('--batch-size', type=int, default=100)
    parser.add_argument('--feed-interval', type=float, default=2.0, help='Seconds between intake batches, from 0.1 to 60')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('port must be from 1024 to 65535')
    if not 0.1 <= args.feed_interval <= 60:
        parser.error('feed interval must be from 0.1 to 60 seconds')
    feed = None
    if args.feed:
        from .transport import HSPFeed
        feed = HSPFeed(sensor_id=os.environ.get('REFINERY_HSP_SENSOR_ID', ''),
                       token=os.environ.get('REFINERY_HSP_SENSOR_TOKEN', ''),
                       state_path=args.feed_state, batch_size=args.batch_size,
                       origin=os.environ.get('REFINERY_HSP_ORIGIN', 'https://fly-orion-api-prod.fly.dev'))
    serve(LabConfig(trains=args.trains, seed=args.seed, speed=args.speed), args.port, feed, args.feed_interval)


if __name__ == '__main__':
    main()
