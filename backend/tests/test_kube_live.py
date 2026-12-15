from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.kube_live import LiveCollector
from app.main import create_app

from .fakes import (
    NODES,
    FakeApps,
    FakeCore,
    FakeCustom,
    FakePolicy,
    k_deployment,
    k_event,
    k_node,
    k_pdb,
    k_pod,
    repair_event,
)


def make_collector(events=None, custom=None, nodes=None):
    nodes = nodes or [
        k_node(NODES[0], zone="eastus2-1"),
        k_node(NODES[1], ready="False", zone="eastus2-2", taints=[("node.kubernetes.io/unreachable", "NoExecute", None)],
               unschedulable=True),
        k_node(NODES[2], zone="eastus2-3", sku=None),
    ]
    pods = [
        k_pod("loadgen-1", "aks-demo-tools", NODES[0]),
        k_pod("a-1", "aks-demo-a", NODES[1], ready=False),
        k_pod("b-0", "aks-demo-b", NODES[0]),
        k_pod("b-1", "aks-demo-b", NODES[1], deleting=True),
        k_pod("b-2", "aks-demo-b", NODES[2], restarts=2),
        k_pod("coredns", "kube-system", NODES[0]),
        k_pod("pending", "aks-demo-b", None, phase="Pending", ready=False),
    ]
    apps = FakeApps({"aks-demo-a": [k_deployment("demo-app", 1, None)], "aks-demo-b": [k_deployment("demo-app", 3, 2)]})
    policy = FakePolicy({"aks-demo-b": [k_pdb(allowed=0)]})
    core = FakeCore(nodes, pods, events or [])
    return LiveCollector(core, apps, policy, custom), core


def test_nodes_collect_zone_sku_taints_readiness_and_pod_counts():
    collector, _ = make_collector()
    nodes = {n.name: n for n in collector.nodes()}
    n0, n1, n2 = nodes[NODES[0]], nodes[NODES[1]], nodes[NODES[2]]
    assert (n0.zone, n0.vmSku, n0.status, n0.kubeletVersion) == ("eastus2-1", "Standard_D2s_v5", "Ready", "v1.33.1")
    assert n1.status == "NotReady" and n1.unschedulable and n1.taints == ["node.kubernetes.io/unreachable:NoExecute"]
    assert n1.readyTransitionTime == "2026-12-01T00:00:00Z"
    assert n2.vmSku is None
    assert (n0.podCount, n0.appReplicas.a, n0.appReplicas.b) == (3, 0, 1)  # loadgen + b-0 + coredns
    assert (n1.podCount, n1.appReplicas.a, n1.appReplicas.b) == (1, 1, 0)  # terminating b-1 not counted
    assert n2.appReplicas.b == 1
    assert all(n.source == "live" and n.cpuPct is None and n.memPct is None for n in nodes.values())


def test_pods_scenarios_phase_and_restarts():
    collector, _ = make_collector()
    pods = {p.name: p for p in collector.pods()}
    assert pods["a-1"].scenario == "a" and not pods["a-1"].ready
    assert pods["b-2"].restarts == 2 and pods["b-2"].scenario == "b"
    assert pods["loadgen-1"].scenario == "tools" and pods["coredns"].scenario == "system"
    assert pods["b-1"].phase == "Terminating"
    assert pods["pending"].node is None
    assert [p.name for p in collector.pods("aks-demo-a")] == ["a-1"]


def test_metrics_from_metrics_server_else_null():
    custom = FakeCustom([{"metadata": {"name": NODES[0]}, "usage": {"cpu": "500000000n", "memory": "2Gi"}}])
    collector, _ = make_collector(custom=custom)
    n0 = {n.name: n for n in collector.nodes()}[NODES[0]]
    assert n0.cpuPct == 25.0 and n0.memPct == 25.0
    collector, _ = make_collector(custom=FakeCustom(fail=True))
    assert all(n.cpuPct is None for n in collector.nodes())


def test_replicas_and_pdb():
    collector, _ = make_collector()
    assert collector.replicas() == {"a": {"desired": 1, "available": 0}, "b": {"desired": 3, "available": 2}}
    assert collector.pdbs()["b"]["disruptionsAllowed"] == 0


def test_events_parsed_newest_first_and_auto_repair_flag():
    events = [
        k_event("1", "NodeNotReady", name=NODES[1], source_component="node-controller", ts=datetime(2026, 12, 1, 10, tzinfo=UTC)),
        repair_event("2", "NodeRebootStart", NODES[1], 5),
    ]
    collector, _ = make_collector(events=events)
    parsed = collector.events()
    assert [e.reason for e in parsed] == ["NodeRebootStart", "NodeNotReady"]
    assert parsed[0].isAksAutoRepair and not parsed[1].isAksAutoRepair


def test_live_node_status_reflects_real_repair_events():
    events = [repair_event("1", "NodeRebootStart", NODES[1], 4)]
    collector, _ = make_collector(events=events)
    node = {n.name: n for n in collector.nodes()}[NODES[1]]
    assert node.status == "Repairing" and node.activeRepair.action == "reboot"


def test_collector_only_uses_read_calls():
    collector, core = make_collector()
    collector.nodes()
    collector.pods()
    collector.events()
    collector.replicas()
    assert set(core.calls) <= {"list_node", "list_pod_for_all_namespaces", "list_event_for_all_namespaces"}


def test_live_module_has_no_write_verbs():
    source = Path(__file__).resolve().parents[1].joinpath("app", "kube_live.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(create|delete|patch|replace|connect|evict)_[a-z_]+\(", source)
    assert "client.V1Eviction" not in source


@pytest.fixture
def live_client(tmp_path):
    settings = Settings(event_store_dir=tmp_path / "events", recordings_dir=tmp_path / "rec", live_enabled=True,
                        subscription_name="ME-MngEnvMCAP198341-vinodsoni-1", stream_interval=0.01)
    app = create_app(settings)
    events = [repair_event("1", "NodeRebootStart", NODES[1], 4),
              k_event("0", "NodeNotReady", name=NODES[1], source_component="node-controller", ts=datetime.now(UTC))]
    collector, _ = make_collector(events=events)
    app.state.ctx.set_collector(collector)
    return TestClient(app), app


def test_live_endpoints_are_sourced_live(live_client):
    client, _ = live_client
    nodes = client.get("/api/nodes", params={"mode": "live"}).json()
    assert {n["source"] for n in nodes} == {"live"}
    overview = client.get("/api/overview", params={"mode": "live"}).json()
    assert overview["mode"] == overview["source"] == "live"
    assert overview["repairingNodes"] == 1 and overview["activeRepair"] is True
    assert overview["replicas"]["b"] == {"desired": 3, "available": 2}
    assert overview["availability"] == {"a": None, "b": None}  # no LOADGEN_URL -> no requests -> n/a, never 100
    lifecycle = client.get("/api/lifecycle", params={"mode": "live"}).json()
    stages = {s["id"]: s["status"] for s in lifecycle["stages"]}
    assert stages["detected"] == "observed" and stages["reboot"] == "in_progress" and lifecycle["simulated"] is False
    events = client.get("/api/events", params={"mode": "live"}).json()
    assert {e["source"] for e in events} == {"live"}
    metrics = client.get("/api/metrics", params={"mode": "live"}).json()
    assert metrics["unavailableReason"] and metrics["source"] == "live"


def test_live_events_are_persisted(live_client, tmp_path):
    client, _ = live_client
    client.get("/api/events", params={"mode": "live"})
    client.get("/api/events", params={"mode": "live"})
    lines = [line for f in (tmp_path / "events").glob("*.jsonl") for line in f.read_text().splitlines()]
    assert len(lines) == 2


def test_live_kube_failure_is_503_not_simulation(live_client):
    client, app = live_client

    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("boom")

    collector, _ = make_collector()
    collector.core = Broken()
    app.state.ctx.set_collector(collector)
    r = client.get("/api/nodes", params={"mode": "live"})
    assert r.status_code == 503 and r.json()["detail"] == "live_unavailable"


def test_live_unavailable_never_falls_back(client):
    for path in ("overview", "nodes", "pods", "events", "metrics", "timeline", "lifecycle", "stream", "events/export"):
        r = client.get(f"/api/{path}", params={"mode": "live"})
        assert r.status_code == 503, path
        assert r.json()["detail"] == "live_unavailable" and "reason" in r.json()
    assert client.post("/api/recordings", json={"name": "x", "mode": "live"}).status_code == 503
    assert client.post("/api/report", json={"mode": "live"}).status_code == 503
