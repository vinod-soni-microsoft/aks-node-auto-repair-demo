import json
import os
import sys
import threading
import urllib.error
import urllib.request
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app  # noqa: E402


@pytest.fixture()
def server(monkeypatch):
    monkeypatch.setenv("POD_NAME", "demo-app-xyz")
    monkeypatch.setenv("NODE_NAME", "aks-nodepool1-1")
    monkeypatch.setenv("NODE_ZONE", "eastus2-2")
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    monkeypatch.setenv("SCENARIO", "b")
    state = app.AppState()
    srv = app.make_server(0, state)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, state
    srv.shutdown()
    srv.server_close()


def get(srv, path):
    url = f"http://127.0.0.1:{srv.server_address[1]}{path}"
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_root_returns_identity(server):
    srv, _ = server
    status, body = get(srv, "/")
    assert status == 200
    assert body["pod"] == "demo-app-xyz"
    assert body["node"] == "aks-nodepool1-1"
    assert body["zone"] == "eastus2-2"
    assert body["version"] == "1.2.3"
    assert body["scenario"] == "b"
    assert body["health"] == "healthy"
    uuid.UUID(body["requestId"])
    assert body["timestamp"]


def test_request_ids_unique(server):
    srv, _ = server
    ids = {get(srv, "/")[1]["requestId"] for _ in range(5)}
    assert len(ids) == 5


def test_probes_ok(server):
    srv, _ = server
    for path in ("/healthz", "/readyz", "/startupz"):
        assert get(srv, path)[0] == 200


def test_ready_fails_when_shutting_down_but_liveness_ok(server):
    srv, state = server
    state.shutting_down.set()
    assert get(srv, "/readyz")[0] == 503
    assert get(srv, "/healthz")[0] == 200
    assert get(srv, "/")[0] == 200  # still serves during drain


def test_startup_delay():
    state = app.AppState(startup_delay=3600)
    assert not state.started


def test_unknown_path_404(server):
    srv, _ = server
    assert get(srv, "/nope")[0] == 404


def test_empty_zone_allowed(server, monkeypatch):
    srv, _ = server
    monkeypatch.delenv("NODE_ZONE")
    assert get(srv, "/")[1]["zone"] == ""
