"""Event-store persistence/dedup across restarts and the recording -> replay -> report round trip."""
from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import BACKEND, ROOT, free_port, start_backend, wait_for

sys.path.insert(0, str(ROOT / "tests" / "fakes"))
from live_collector import build_collector  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.simulation import SimulationEngine  # noqa: E402

SEED_ID = "sample-simulation-auto-repair"


def live_client(fakes, scratch: Path, events=None, with_default_events: bool = True) -> TestClient:
    settings = Settings(
        subscription_name="TEST DOUBLE", event_store_dir=scratch / "events", recordings_dir=scratch / "recordings",
        live_enabled=True, stream_interval=0.05, cors_origins=(),
    )
    app = create_app(settings)
    app.state.ctx.set_collector(build_collector(fakes, events, with_default_events=with_default_events))
    return TestClient(app)


def stored_lines(scratch: Path) -> list[dict]:
    out = []
    for f in sorted((scratch / "events").glob("*.jsonl")):
        out += [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
    return out


def test_events_are_persisted_deduplicated_and_survive_a_restart(fakes, scratch):
    now = datetime.now(UTC)
    first = live_client(fakes, scratch)
    r = first.get("/api/events?mode=live&limit=500")
    assert r.status_code == 200
    ids = {e["id"] for e in r.json()}
    assert {"ev-1:1", "ev-2:1"} <= ids

    files = list((scratch / "events").glob("*.jsonl"))
    assert files and all(len(f.stem) == 10 for f in files)  # <yyyy-mm-dd>.jsonl
    assert len(stored_lines(scratch)) == 2

    # reading again (several refreshes) never duplicates lines
    for _ in range(3):
        first.get("/api/events?mode=live")
    assert len(stored_lines(scratch)) == 2

    # "restart": brand new application context, same directory, and a cluster that has already forgotten the events
    restarted = live_client(fakes, scratch, with_default_events=False)
    again = restarted.get("/api/events?mode=live&limit=500").json()
    assert {"ev-1:1", "ev-2:1"} <= {e["id"] for e in again}, "persisted events must survive a restart"
    assert all(e["source"] == "live" for e in again)
    assert len(stored_lines(scratch)) == 2

    # a repeated Kubernetes event (same uid, higher count) is a new occurrence; the same occurrence is never stored twice
    repeated = fakes.k_event("ev-1", "Scheduled", "Pod", "demo-b-0", component="default-scheduler", count=2,
                             ts=now - timedelta(minutes=1), ns="aks-demo-b")
    third = live_client(fakes, scratch, events=[repeated], with_default_events=True)
    third.get("/api/events?mode=live")
    third.get("/api/events?mode=live")
    ids_after = [e["id"] for e in stored_lines(scratch)]
    assert sorted(ids_after) == ["ev-1:1", "ev-1:2", "ev-2:1"]
    assert len(ids_after) == len(set(ids_after))


def test_event_store_ignores_corrupt_lines_and_keeps_honest_source(fakes, scratch):
    first = live_client(fakes, scratch)
    first.get("/api/events?mode=live")
    path = next((scratch / "events").glob("*.jsonl"))
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{ this is not json\n\n")
    restarted = live_client(fakes, scratch, with_default_events=False)
    events = restarted.get("/api/events?mode=live").json()
    assert len(events) >= 2
    # nothing in a live read may be attributed to AKS auto-repair unless the component says so
    assert not any(e["isAksAutoRepair"] for e in events)


def test_aks_auto_repair_flag_only_for_the_aks_auto_repair_component(fakes, scratch):
    now = datetime.now(UTC)
    real = fakes.k_event("rep-1", "NodeRebootStart", "Node", fakes.NODES[1], component="aks-auto-repair",
                         ts=now - timedelta(minutes=2), message="reboot started")
    imposter = fakes.k_event("rep-2", "NodeRebootStart", "Node", fakes.NODES[2], component="someone-else",
                             ts=now - timedelta(minutes=2), message="not from aks")
    client = live_client(fakes, scratch, events=[real, imposter])
    events = {e["id"]: e for e in client.get("/api/events?mode=live&limit=500").json()}
    assert events["rep-1:1"]["isAksAutoRepair"] is True
    assert events["rep-2:1"]["isAksAutoRepair"] is False
    nodes = {n["name"]: n for n in client.get("/api/nodes?mode=live").json()}
    assert nodes[fakes.NODES[1]]["status"] == "Repairing"
    assert nodes[fakes.NODES[2]]["status"] == "Ready"


def test_simulation_recording_replay_and_report_round_trip_in_process(scratch):
    clock = {"now": datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)}
    settings = Settings(event_store_dir=scratch / "events", recordings_dir=scratch / "recordings", live_enabled=False,
                        cors_origins=())
    app = create_app(settings)
    ctx = app.state.ctx
    ctx.simulation = SimulationEngine(seed=42, clock=lambda: clock["now"])
    client = TestClient(app)

    client.post("/api/simulation/scenario", json={"scenario": "auto_repair_success"})
    clock["now"] += timedelta(seconds=70)  # whole simulated arc: NotReady -> reboot -> Recovered
    created = client.post("/api/recordings", json={"mode": "simulation", "name": "Round trip", "description": "it"})
    assert created.status_code == 201
    summary = created.json()
    assert summary["capturedFrom"] == "simulation" and "SIMULATION" in summary["label"]
    rec_id = summary["id"]
    assert (scratch / "recordings" / f"{rec_id}.json").exists()

    rec = client.get(f"/api/recordings/{rec_id}").json()
    assert {"events", "nodes", "metrics", "timeline", "lifecycle"} <= set(rec)
    assert rec["events"] and all(e["source"] == "simulation" and not e["isAksAutoRepair"] for e in rec["events"])
    assert {"NodeNotReady", "NodeRebootStart"} <= {e["reason"] for e in rec["events"]}

    assert client.get("/api/overview?mode=replay").status_code == 409
    started = client.post("/api/replay/start", json={"recordingId": rec_id, "speed": 100}).json()
    assert started["active"] and started["capturedFrom"] == "simulation"
    overview = client.get("/api/overview?mode=replay").json()
    assert overview["mode"] == "replay" and overview["source"] == "replay"
    events = wait_for(lambda: client.get("/api/events?mode=replay&limit=500").json(), what="replay cursor to reach the first event")
    assert events and all(e["source"] == "replay" and not e["isAksAutoRepair"] for e in events)
    assert all(n["source"] == "replay" for n in client.get("/api/nodes?mode=replay").json())

    # report from the recording keeps the true origin on every section
    report = client.post("/api/report", json={"mode": "replay", "recordingId": rec_id, "format": "json"})
    assert report.status_code == 200
    data = report.json()
    assert data["mode"] == "replay" and data["recording"]["capturedFrom"] == "simulation"
    assert all(s["source"] == "replay" for s in data["sections"])
    md = client.post("/api/report", json={"mode": "replay", "recordingId": rec_id, "format": "md"}).text
    assert "SIMULATED" in md.upper() or "simulation" in md.lower()

    assert client.post("/api/replay/stop").json()["active"] is False
    assert client.get("/api/overview?mode=replay").status_code == 409
    assert client.post("/api/recordings", json={"mode": "replay", "name": "x"}).status_code == 400
    assert client.post("/api/replay/start", json={"recordingId": "nope", "speed": 1}).status_code == 404
    assert client.get("/api/recordings/..%2Fsecret").status_code in (404, 422)


def test_live_capture_keeps_its_live_label_through_replay(fakes, scratch):
    client = live_client(fakes, scratch)
    rec = client.post("/api/recordings", json={"mode": "live", "name": "Live capture"}).json()
    assert rec["capturedFrom"] == "live" and rec["label"].startswith("LIVE capture")
    client.post("/api/replay/start", json={"recordingId": rec["id"], "speed": 50})
    state = client.get("/api/replay/state").json()
    assert state["active"] and state["capturedFrom"] == "live" and state["source"] == "replay"
    assert client.get("/api/overview?mode=replay").json()["source"] == "replay"


def test_seeded_recording_is_labelled_with_its_true_origin(scratch):
    data = json.loads((ROOT / "reports" / "recordings" / f"{SEED_ID}.json").read_text(encoding="utf-8"))
    assert data["capturedFrom"] == "simulation"
    assert "NOT real AKS telemetry" in data["description"]
    assert data["events"] and all(e["component"] == "simulator" and not e["isAksAutoRepair"] for e in data["events"])
    assert all(e["source"] == "simulation" for e in data["events"])


def test_recordings_and_replay_work_across_real_backend_processes(spawn, scratch):
    """Real uvicorn processes: record in simulation, restart the backend, replay the persisted recording."""
    rec_dir = scratch / "recordings"
    env = {"RECORDINGS_DIR": str(rec_dir), "EVENT_STORE_DIR": str(scratch / "events")}
    port = free_port()
    first = start_backend(spawn, port, env, "backend-1")
    base = f"http://127.0.0.1:{port}"
    assert httpx.post(f"{base}/api/simulation/scenario", json={"scenario": "node_failure"}).status_code == 200
    time.sleep(5)  # NodeNotReady is emitted 4 s into the scenario
    created = httpx.post(f"{base}/api/recordings", json={"mode": "simulation", "name": "Across restart"})
    assert created.status_code == 201, created.text
    rec_id = created.json()["id"]
    first.stop()

    port2 = free_port()
    start_backend(spawn, port2, env, "backend-2")
    base2 = f"http://127.0.0.1:{port2}"
    listed = httpx.get(f"{base2}/api/recordings").json()
    assert rec_id in [r["id"] for r in listed]
    assert httpx.post(f"{base2}/api/replay/start", json={"recordingId": rec_id, "speed": 100}).status_code == 200
    nodes = httpx.get(f"{base2}/api/nodes?mode=replay").json()
    assert len(nodes) == 3 and all(n["source"] == "replay" for n in nodes)
    events = wait_for(lambda: httpx.get(f"{base2}/api/events?mode=replay").json(), what="replay events")
    assert any(e["reason"] == "NodeNotReady" for e in events)
    assert all(not e["isAksAutoRepair"] for e in events)
    # the SSE stream emits replay snapshots (count=1 stops after one)
    stream = httpx.get(f"{base2}/api/stream", params={"mode": "replay", "count": 1}, timeout=10)
    assert "event: snapshot" in stream.text and '"source":"replay"' in stream.text.replace(" ", "")


@pytest.mark.parametrize("mode", ["simulation"])
def test_sse_stream_snapshot_has_all_sections(scratch, mode):
    app = create_app(Settings(event_store_dir=scratch / "e", recordings_dir=scratch / "r", live_enabled=False,
                              stream_interval=0.01, cors_origins=()))
    client = TestClient(app)
    text = client.get("/api/stream", params={"mode": mode, "count": 1}).text
    data_line = next(line for line in text.splitlines() if line.startswith("data:"))
    snap = json.loads(data_line[5:])
    assert set(snap) >= {"overview", "nodes", "pods", "events", "metrics", "timeline"}
    assert snap["overview"]["source"] == mode
    assert BACKEND.exists()
