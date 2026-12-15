from __future__ import annotations

import csv
import io
import json
from datetime import timedelta

import httpx
import pytest

from app.routers import proxy as proxy_module
from app.seed_recording import SEED_ID, build_seed_recording


def sim(client, scenario):
    assert client.post("/api/simulation/scenario", json={"scenario": scenario}).status_code == 200


def advance(ctx, seconds):
    """Freezes the simulation clock `seconds` after the current scenario started."""
    engine = ctx.simulation
    start = engine.scenario_started
    engine._clock = lambda: start + timedelta(seconds=seconds)


def test_health_and_config(client):
    assert client.get("/api/health").json() == {"status": "ok", "version": "1.0.0"}
    cfg = client.get("/api/config").json()
    assert cfg["liveAvailable"] is False and "disabled" in cfg["liveReason"]
    assert cfg["experimentsEnabled"] is False and cfg["readOnly"] is True
    assert cfg["cluster"]["clusterName"] == "aks-autorepair-demo"


def test_default_mode_is_simulation_and_labelled(client):
    overview = client.get("/api/overview").json()
    assert overview["mode"] == "simulation" and overview["source"] == "simulation"
    assert "SIMULATION" in overview["simulatedLabel"]
    assert overview["totalNodes"] == 3 and overview["readyNodes"] == 3
    assert overview["availability"]["a"] == 100.0
    nodes = client.get("/api/nodes").json()
    assert len(nodes) == 3 and {n["source"] for n in nodes} == {"simulation"}
    assert {p["scenario"] for p in client.get("/api/pods").json()} == {"a", "b", "tools", "system"}
    assert [p["namespace"] for p in client.get("/api/pods", params={"namespace": "aks-demo-a"}).json()] == ["aks-demo-a"]


def test_invalid_mode_rejected_and_replay_requires_active(client):
    assert client.get("/api/nodes", params={"mode": "bogus"}).status_code == 422
    r = client.get("/api/nodes", params={"mode": "replay"})
    assert r.status_code == 409 and r.json()["detail"] == "replay_not_active"


def test_simulation_scenarios_via_api(client):
    assert client.get("/api/simulation/state").json()["scenario"] == "normal"
    assert client.post("/api/simulation/scenario", json={"scenario": "nope"}).status_code == 422
    sim(client, "node_failure")
    assert client.get("/api/simulation/state").json()["scenario"] == "node_failure"
    events = client.get("/api/events").json()
    assert events and all(e["isAksAutoRepair"] is False and e["component"] == "simulator" for e in events)
    assert client.post("/api/simulation/reset").json()["scenario"] == "normal"


def test_events_filters_and_limit(client, ctx):
    sim(client, "pod_failure")
    advance(ctx, 300)  # whole script elapsed
    all_events = client.get("/api/events", params={"limit": 500}).json()
    assert len(all_events) > 4
    assert all_events == sorted(all_events, key=lambda e: (e["timestamp"], e["id"]), reverse=True)
    assert len(client.get("/api/events", params={"limit": 2}).json()) == 2
    killing = client.get("/api/events", params={"reason": "killing"}).json()
    assert killing and {e["reason"] for e in killing} == {"Killing"}
    assert client.get("/api/events", params={"q": "assigned"}).json()
    assert client.get("/api/events", params={"severity": "error"}).json() == []
    assert all(e["node"] for e in client.get("/api/events", params={"node": all_events[0]["node"] or "x"}).json())


def test_events_export_json_and_csv(client):
    sim(client, "auto_repair_success")
    r = client.get("/api/events/export", params={"format": "csv"})
    assert r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert rows and set(rows[0]) >= {"id", "timestamp", "reason", "isAksAutoRepair", "source"}
    r = client.get("/api/events/export", params={"format": "json"})
    assert json.loads(r.text) and "attachment" in r.headers["content-disposition"]
    assert client.get("/api/events/export", params={"format": "xml"}).status_code == 422


def test_metrics_timeline_lifecycle_endpoints(client):
    m = client.get("/api/metrics", params={"window": 120}).json()
    assert m["windowSeconds"] == 120 and set(m["targets"]) == {"a", "b"} and "replicas" in m and m["source"] == "simulation"
    assert isinstance(client.get("/api/timeline").json(), list)
    lifecycle = client.get("/api/lifecycle").json()
    assert [s["id"] for s in lifecycle["stages"]] == ["healthy", "unhealthy", "detected", "detection_period", "reboot",
                                                      "reimage", "redeploy", "retry", "recovered_or_manual"]
    assert lifecycle["documented"] is True and lifecycle["simulated"] is True


def test_stream_yields_snapshot(client):
    with client.stream("GET", "/api/stream", params={"mode": "simulation", "count": 2}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    assert body.count("event: snapshot") == 2
    data = next(line for line in body.splitlines() if line.startswith("data: "))
    snap = json.loads(data[len("data: "):])
    assert set(snap) >= {"overview", "nodes", "pods", "events", "metrics", "timeline"}
    assert len(snap["events"]) <= 50 and snap["overview"]["source"] == "simulation"


def test_recording_create_list_get_and_replay(client):
    sim(client, "auto_repair_success")
    advance(client.app.state.ctx, 75)
    created = client.post("/api/recordings", json={"name": "My Test!", "mode": "simulation", "description": "d"})
    assert created.status_code == 201
    rec = created.json()
    assert rec["capturedFrom"] == "simulation" and rec["id"].startswith("my-test-")
    assert [r["id"] for r in client.get("/api/recordings").json()] == [rec["id"]]
    full = client.get(f"/api/recordings/{rec['id']}").json()
    assert full["events"] and full["nodeHistory"] and full["capturedFrom"] == "simulation"
    assert client.get("/api/recordings/missing").status_code == 404
    assert client.get("/api/recordings/..%2Fetc").status_code in (404, 422)
    assert client.post("/api/recordings", json={"name": "x", "mode": "replay"}).status_code == 400

    state = client.post("/api/replay/start", json={"recordingId": rec["id"], "speed": 100}).json()
    assert state["active"] and state["capturedFrom"] == "simulation"
    assert client.get("/api/replay/state").json()["active"]
    nodes = client.get("/api/nodes", params={"mode": "replay"}).json()
    assert {n["source"] for n in nodes} == {"replay"}
    events = client.get("/api/events", params={"mode": "replay"}).json()
    assert all(e["source"] == "replay" and e["isAksAutoRepair"] is False for e in events)
    overview = client.get("/api/overview", params={"mode": "replay"}).json()
    assert overview["mode"] == overview["source"] == "replay"
    assert "SIMULATED" in overview["simulatedLabel"]
    lifecycle = client.get("/api/lifecycle", params={"mode": "replay"}).json()
    assert lifecycle["source"] == "replay" and lifecycle["simulated"] is True
    assert client.post("/api/replay/start", json={"recordingId": "nope", "speed": 1}).status_code == 404
    assert client.post("/api/replay/start", json={"recordingId": rec["id"], "speed": 0}).status_code == 422
    assert client.post("/api/replay/stop").json()["active"] is False
    assert client.get("/api/nodes", params={"mode": "replay"}).status_code == 409


def test_replay_cursor_reveals_events_progressively(ctx):
    from datetime import timedelta

    from app.providers import ReplayProvider
    from app.recordings import time_range

    rec = build_seed_recording()
    start, end = time_range(rec)
    early = ReplayProvider(rec, start + timedelta(seconds=130)).events()
    late = ReplayProvider(rec, end).events()
    assert len(early) < len(late)
    assert all(e.source == "replay" for e in late)
    assert not any(e.isAksAutoRepair for e in late)


def test_seed_recording_is_labelled_simulation():
    rec = build_seed_recording()
    assert rec["id"] == SEED_ID and rec["capturedFrom"] == "simulation"
    assert "SIMULATION" in rec["label"] and "NOT real" in rec["description"]
    assert not any(e["isAksAutoRepair"] for e in rec["events"])


def test_report_formats_and_labels(client):
    sim(client, "auto_repair_success")
    ctx = client.app.state.ctx
    ctx.simulation.scenario_started = ctx.simulation.scenario_started.replace(year=2000)
    html = client.post("/api/report", json={"mode": "simulation", "format": "html"})
    assert html.headers["content-type"].startswith("text/html") and "attachment" in html.headers["content-disposition"]
    assert "SIMULATION" in html.text and "learn.microsoft.com/azure/aks/node-auto-repair" in html.text
    assert "Limitations" in html.text and "best effort" in html.text.lower()
    data = json.loads(client.post("/api/report", json={"mode": "simulation", "format": "json"}).text)
    assert data["mode"] == "simulation" and all(s["source"] == "simulation" for s in data["sections"])
    assert all("SIMULATED" in s["sourceLabel"] for s in data["sections"])
    md = client.post("/api/report", json={"mode": "simulation", "format": "md"}).text
    assert md.startswith("# ") and "Source: **simulation" in md
    assert client.post("/api/report", json={"mode": "simulation", "format": "pdf"}).status_code == 422


def test_report_never_invents_numbers(client):
    # Pod failure has no NotReady/Ready events and no repair events: no recovery durations may appear.
    sim(client, "pod_failure")
    advance(client.app.state.ctx, 300)
    data = client.post("/api/report", json={"mode": "simulation", "format": "json"}).json()
    recovery = next(s for s in data["sections"] if s["id"] == "recovery")
    assert recovery["content"]["durations"] == [] and recovery["content"]["note"]


def test_report_recovery_times_come_from_event_timestamps(client):
    sim(client, "auto_repair_success")
    advance(client.app.state.ctx, 300)
    data = client.post("/api/report", json={"mode": "simulation", "format": "json"}).json()
    durations = {d["label"]: d["seconds"] for d in next(s for s in data["sections"] if s["id"] == "recovery")["content"]["durations"]}
    assert durations["NotReady to Ready"] == 52  # 4s NotReady -> 56s NodeReady in the script
    assert durations["reboot completed"] == 16


def test_report_from_recording_is_labelled_replay_and_customer_masks(client):
    ctx = client.app.state.ctx
    rec = build_seed_recording()
    rec["events"][0]["message"] = "contains sub 11111111-2222-3333-4444-555555555555 and ME-MngEnvMCAP198341-vinodsoni-1"
    ctx.recordings.save(rec)
    plain = client.post("/api/report", json={"recordingId": SEED_ID, "format": "json"}).json()
    assert plain["mode"] == "replay" and "captured from simulation" in plain["sourceLabel"]
    assert plain["customerMode"] is False
    assert next(s for s in plain["sections"] if s["id"] == "cluster")["content"]["subscriptionName"] == "ME-MngEnvMCAP198341-vinodsoni-1"
    masked = client.post("/api/report", json={"recordingId": SEED_ID, "format": "json", "customer": True}).text
    assert "ME-MngEnvMCAP198341-vinodsoni-1" not in masked and "11111111-2222-3333-4444-555555555555" not in masked
    assert "[masked]" in masked
    html = client.post("/api/report", json={"recordingId": SEED_ID, "format": "html", "customer": True}).text
    assert "ME-MngEnvMCAP198341" not in html and "REPLAY" in html
    assert client.post("/api/report", json={"recordingId": "missing", "format": "md"}).status_code == 404


def test_cors_limited_to_localhost(client):
    ok = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


# ------------------------------------------------------------------ runner proxy
def test_proxy_503_when_runner_not_configured_or_unreachable(client, ctx):
    for method, path in (("post", "/api/experiments/start"), ("get", "/api/experiments/current"),
                         ("post", "/api/workloads/a/deploy"), ("delete", "/api/workloads/a"), ("post", "/api/traffic/start")):
        r = getattr(client, method)(path)
        assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled", path
    object.__setattr__(ctx.settings, "runner_url", "http://127.0.0.1:9")
    object.__setattr__(ctx.settings, "runner_token", "t")
    r = client.get("/api/experiments/current")
    assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled"


def test_proxy_forwards_token_and_body(client, ctx, monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["token"] = request.headers.get("x-runner-token")
        seen["path"] = request.url.path
        seen["query"] = dict(request.url.params)
        seen["body"] = request.content
        return httpx.Response(200, json={"ok": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(proxy_module.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    object.__setattr__(ctx.settings, "runner_url", "http://runner:8001")
    object.__setattr__(ctx.settings, "runner_token", "secret-token")
    r = client.post("/api/experiments/preflight?mode=live", json={"scenario": "pod_failure", "targetNode": "n1"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert seen["token"] == "secret-token" and seen["path"] == "/api/experiments/preflight"
    assert "mode" not in seen["query"] and json.loads(seen["body"])["targetNode"] == "n1"


def test_runner_status_reports_enabled_runner(ctx, monkeypatch):
    proxy_module._status_cache.clear()
    object.__setattr__(ctx.settings, "runner_url", "http://runner:8001")
    monkeypatch.setattr(proxy_module.httpx, "get", lambda *a, **k: httpx.Response(200, json={"experimentsEnabled": True},
                                                                                  request=httpx.Request("GET", "http://x")))
    assert proxy_module.runner_status(ctx) is True
    proxy_module._status_cache.clear()
    monkeypatch.setattr(proxy_module.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert proxy_module.runner_status(ctx) is False


def test_dashboard_api_has_no_kubernetes_write_capability():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if re.search(r"\b(create|delete|patch|replace|connect)_(namespaced_|node|pod|cluster)\w*\(", text) or "V1Eviction" in text:
            offenders.append(path.name)
    assert offenders == []


@pytest.mark.parametrize("path", ["/api/nodes", "/api/overview"])
def test_responses_have_source_field(client, path):
    data = client.get(path).json()
    items = data if isinstance(data, list) else [data]
    assert all(i["source"] == "simulation" for i in items)
