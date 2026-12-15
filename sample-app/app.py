"""Minimal sample web app for the AKS node auto-repair demo (stdlib only).

Contract (docs/DESIGN-CONTRACT.md section 4):
  GET /         -> JSON identity of the serving pod/node/zone
  GET /healthz  -> liveness
  GET /readyz   -> readiness (503 once SIGTERM was received so the pod leaves the endpoints)
  GET /startupz -> startup probe
Env: POD_NAME, NODE_NAME, NODE_ZONE (may be empty), APP_VERSION, SCENARIO, PORT,
     DRAIN_SECONDS (time to keep serving after SIGTERM, default 5),
     STARTUP_DELAY_SECONDS (simulated slow start, default 0).
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROBE_PATHS = {"/healthz", "/readyz", "/startupz"}


def log(level: str, message: str, **fields) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "level": level,
        "msg": message,
        "pod": os.environ.get("POD_NAME", ""),
    }
    record.update(fields)
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


class AppState:
    def __init__(self, startup_delay: float = 0.0) -> None:
        self.started_at = time.monotonic()
        self.startup_delay = startup_delay
        self.shutting_down = threading.Event()

    @property
    def started(self) -> bool:
        return time.monotonic() - self.started_at >= self.startup_delay


def identity(request_id: str | None = None) -> dict:
    return {
        "pod": os.environ.get("POD_NAME", "unknown"),
        "node": os.environ.get("NODE_NAME", "unknown"),
        "zone": os.environ.get("NODE_ZONE", ""),
        "version": os.environ.get("APP_VERSION", "dev"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "requestId": request_id or str(uuid.uuid4()),
        "health": "healthy",
        "scenario": os.environ.get("SCENARIO", ""),
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "demo-app"
    state: AppState = AppState()

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # One request per connection so load re-balances across pods after failures.
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        path = self.path.split("?", 1)[0]
        state = self.state
        if path == "/":
            payload = identity()
            self._send(200, payload)
            log("info", "request", path=path, status=200, requestId=payload["requestId"],
                client=self.client_address[0])
        elif path == "/healthz":
            self._send(200, {"status": "alive"})
        elif path == "/readyz":
            if state.shutting_down.is_set():
                self._send(503, {"status": "shutting_down"})
            elif not state.started:
                self._send(503, {"status": "starting"})
            else:
                self._send(200, {"status": "ready"})
        elif path == "/startupz":
            if state.started:
                self._send(200, {"status": "started"})
            else:
                self._send(503, {"status": "starting"})
        else:
            self._send(404, {"error": "not_found"})
            log("warning", "request", path=path, status=404)

    def log_message(self, format: str, *args) -> None:  # silence default access log
        return


def make_server(port: int, state: AppState | None = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"state": state or AppState()})
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    server.daemon_threads = True
    return server


def main() -> int:
    port = int(os.environ.get("PORT", "8080"))
    drain = float(os.environ.get("DRAIN_SECONDS", "5"))
    state = AppState(float(os.environ.get("STARTUP_DELAY_SECONDS", "0")))
    server = make_server(port, state)

    def shutdown_worker() -> None:
        # Readiness is already failing; keep serving while endpoints are removed, then stop.
        log("info", "sigterm_received", drainSeconds=drain)
        state.shutting_down.set()
        time.sleep(drain)
        server.shutdown()

    def on_signal(signum, _frame) -> None:
        # server.shutdown() blocks until serve_forever exits, so run it off the signal handler.
        threading.Thread(target=shutdown_worker, daemon=True).start()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    log("info", "starting", port=port, version=os.environ.get("APP_VERSION", "dev"),
        scenario=os.environ.get("SCENARIO", ""))
    server.serve_forever()
    server.server_close()
    log("info", "stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
