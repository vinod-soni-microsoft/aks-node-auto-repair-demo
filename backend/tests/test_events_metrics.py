from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.event_store import EventStore
from app.events import categorize, derive_repair_state, is_aks_auto_repair, severity_for
from app.kube_live import parse_event
from app.metrics import (
    availability_pct,
    build_overview,
    empty_stats,
    http_summary,
    normalize_stats,
)

from .fakes import k_event, repair_event


def test_aks_auto_repair_detected_only_for_exact_component():
    assert parse_event(k_event("u1", "NodeRebootStart", component="aks-auto-repair")).isAksAutoRepair
    assert parse_event(k_event("u2", "NodeRebootStart", source_component="aks-auto-repair")).isAksAutoRepair
    kubelet = parse_event(k_event("u3", "NodeRebootStart", source_component="kubelet"))
    assert not kubelet.isAksAutoRepair
    assert kubelet.category == "auto-repair"  # recognised reason, but never claimed as AKS
    assert not parse_event(k_event("u4", "NodeNotReady", source_component="node-controller")).isAksAutoRepair
    assert not is_aks_auto_repair("aks-auto-repair-simulator") and not is_aks_auto_repair(None)


def test_categories_and_severity():
    expected = {
        "NodeRebootStart": "auto-repair", "NodeReimageError": "auto-repair", "NodeRedeployEnd": "auto-repair",
        "NodeNotReady": "node", "NodeReady": "node", "TaintManagerEviction": "eviction", "Evicted": "eviction",
        "EvictionThresholdMet": "eviction", "Scheduled": "scheduling", "FailedScheduling": "scheduling",
        "Killing": "container", "BackOff": "container", "Pulled": "container", "Started": "container",
        "Unhealthy": "container", "SomethingElse": "other",
    }
    for reason, category in expected.items():
        assert categorize(reason) == category, reason
    assert severity_for("NodeRebootError", "Warning") == "error"
    assert severity_for("NodeNotReady", "Warning") == "error"
    assert severity_for("BackOff", "Warning") == "warning"
    assert severity_for("Started", "Normal") == "info"


def test_parse_event_fields():
    ev = parse_event(k_event("abc", "Killing", kind="Pod", name="demo-1", source_component="kubelet", count=3, ns="aks-demo-a",
                             host="node-1", type_="Warning"))
    assert ev.id == "abc:3" and ev.object == "Pod/demo-1" and ev.node == "node-1" and ev.namespace == "aks-demo-a"
    assert ev.source == "live" and ev.severity == "warning"
    assert parse_event(k_event("n", "NodeNotReady", name="node-9")).node == "node-9"


def test_repair_state_derivation():
    now = datetime.now(UTC)
    start = parse_event(repair_event("s", "NodeRebootStart", "n0", 5))
    end = parse_event(repair_event("e", "NodeRebootEnd", "n0", 2))
    assert derive_repair_state([start], "n0", now)[0]["action"] == "reboot"
    assert derive_repair_state([start, end], "n0", now) == (None, True)
    assert derive_repair_state([start], "other", now) == (None, False)
    old = parse_event(repair_event("o", "NodeReimageStart", "n0", 200))
    assert derive_repair_state([old], "n0", now) == (None, False)  # stale start is not "active"
    fake = parse_event(repair_event("f", "NodeRebootStart", "n0", 1, component="kubelet"))
    assert derive_repair_state([fake], "n0", now) == (None, False)  # only aks-auto-repair counts for live data


def test_event_store_dedupes_and_is_append_only(tmp_path):
    store = EventStore(tmp_path / "events")
    events = [parse_event(k_event("u1", "NodeNotReady", ts=datetime(2026, 12, 1, 10, tzinfo=UTC))),
              parse_event(k_event("u1", "NodeNotReady", count=2, ts=datetime(2026, 12, 1, 10, 5, tzinfo=UTC)))]
    assert store.append_many(events) == 2
    assert store.append_many(events) == 0
    assert EventStore(tmp_path / "events").append_many(events) == 0  # survives restart
    files = list((tmp_path / "events").glob("*.jsonl"))
    assert [f.name for f in files] == ["2026-12-01.jsonl"]
    assert len(files[0].read_text().strip().splitlines()) == 2
    json.loads(files[0].read_text().splitlines()[0])
    assert {e.id for e in store.read(days=3650)} == {"u1:1", "u1:2"}


def test_availability_is_null_without_requests():
    assert availability_pct({"total": 0, "success": 0}) is None
    stats = empty_stats(300, "live", "loadgen down")
    assert stats["targets"]["a"]["availabilityPct"] is None
    summary = http_summary(stats, 300)
    assert summary.successRatePct is None and summary.failureRatePct is None and summary.p95LatencyMs is None
    overview = build_overview(Settings(), [], [], {"a": {"desired": 0, "available": 0}, "b": {"desired": 0, "available": 0}},
                              stats, None, "live", 300)
    assert overview.availability.a is None and overview.availability.b is None
    assert overview.source == "live"


def test_availability_recomputed_from_counters():
    raw = {"targets": {"a": {"total": 200, "success": 190, "failed": 10, "availabilityPct": 100.0},
                       "b": {"total": 0, "success": 0, "availabilityPct": 100.0}}}
    stats = normalize_stats(raw, 300, "live")
    assert stats["targets"]["a"]["availabilityPct"] == 95.0
    assert stats["targets"]["b"]["availabilityPct"] is None  # a reported 100 with zero requests is not trusted
    assert http_summary(stats, 300).successRatePct == 95.0


def test_timeline_window_uses_timestamps():
    from app.timeline import event_durations

    now = datetime.now(UTC)
    evs = [parse_event(repair_event("a", "NodeRebootStart", "n0", 10)), parse_event(repair_event("b", "NodeRebootEnd", "n0", 8)),
           parse_event(k_event("c", "NodeNotReady", name="n0", ts=now - timedelta(minutes=12))),
           parse_event(k_event("d", "NodeReady", name="n0", ts=now - timedelta(minutes=7)))]
    durations = {d["label"]: d["seconds"] for d in event_durations(evs)}
    assert durations["reboot completed"] == 120
    assert durations["NotReady to Ready"] == 300


def test_availability_phases_split_real_counters_around_the_observed_outage():
    from app.report import availability_phases

    def bucket(sec: int, ok: int, bad: int) -> dict:
        return {"t": f"2026-12-16T03:50:{sec:02d}Z", "total": ok + bad, "success": ok, "failed": bad}

    stats = {"targets": {
        "a": {"series": [bucket(0, 5, 0), bucket(20, 0, 5), bucket(40, 5, 0)]},
        "b": {"series": [bucket(0, 5, 0), bucket(20, 5, 0), bucket(40, 5, 0)]},
    }}
    durations = [{"label": "NotReady to Ready", "node": "n0", "start": "2026-12-16T03:50:10Z",
                  "end": "2026-12-16T03:50:30Z", "seconds": 20}]
    phases = availability_phases(stats, durations)
    assert phases["targets"]["a"]["before"]["availabilityPct"] == 100.0
    assert phases["targets"]["a"]["during"] == {"total": 5, "success": 0, "failed": 5, "availabilityPct": 0.0}
    assert phases["targets"]["a"]["after"]["failed"] == 0
    assert phases["targets"]["b"]["during"]["availabilityPct"] == 100.0
    # no observed outage -> nothing is invented
    assert availability_phases(stats, []) is None


def test_replay_of_live_capture_derives_node_status_from_recorded_events():
    from app.providers import ReplayProvider

    node = {"name": "n0", "zone": "z1", "vmSku": "s", "status": "Ready", "kubeletVersion": "v1", "cpuPct": None, "memPct": None,
            "podCount": 1, "appReplicas": {"a": 0, "b": 0}, "readyTransitionTime": None, "unschedulable": False,
            "taints": [], "activeRepair": None}

    def ev(i: str, reason: str, ts: str, component: str) -> dict:
        return {"id": i, "timestamp": ts, "node": "n0", "object": "node/n0", "namespace": "", "reason": reason, "message": reason,
                "type": "Normal", "severity": "info", "component": component, "category": "node",
                "isAksAutoRepair": component == "aks-auto-repair", "source": "live"}

    rec = {"capturedFrom": "live", "nodes": [node], "pods": [], "nodeHistory": [{"t": "2026-12-16T04:00:00Z", "nodes": [node], "pods": []}],
           "events": [ev("1", "NodeNotReady", "2026-12-16T03:54:14Z", "node-controller"),
                      ev("2", "NodeRebootStart", "2026-12-16T03:59:56Z", "aks-auto-repair"),
                      ev("3", "NodeRebootEnd", "2026-12-16T04:03:09Z", "aks-auto-repair"),
                      ev("4", "NodeReady", "2026-12-16T04:03:10Z", "kubelet")]}

    def status_at(ts: str) -> str:
        return ReplayProvider(rec, datetime.fromisoformat(ts)).nodes()[0].status

    assert status_at("2026-12-16T03:50:00+00:00") == "Ready"
    assert status_at("2026-12-16T03:55:00+00:00") == "NotReady"
    assert status_at("2026-12-16T04:00:30+00:00") == "Repairing"
    assert status_at("2026-12-16T04:04:00+00:00") == "Recovered"
