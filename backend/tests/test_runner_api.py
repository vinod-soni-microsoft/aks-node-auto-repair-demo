from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import runner.main as runner_main
from runner.config import RunnerSettings
from runner.safety import confirmation_phrase

from .fakes import CLUSTER, NODES, SUB, FakeKube

TOKEN = "s3cret-token"
H = {"X-Runner-Token": TOKEN}
TARGET = NODES[1]

MANIFESTS = """\
apiVersion: v1
kind: Namespace
metadata: {name: aks-demo-a}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: demo-app, namespace: aks-demo-a}
---
apiVersion: v1
kind: Service
metadata: {name: demo-app, namespace: aks-demo-a}
---
apiVersion: v1
kind: Namespace
metadata: {name: aks-demo-b}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: demo-app, namespace: aks-demo-b}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: loadgen, namespace: aks-demo-tools}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: do-not-touch}
"""


def make_client(tmp_path, kube=None, **over):
    (tmp_path / "workloads").mkdir(exist_ok=True)
    (tmp_path / "workloads" / "all.yaml").write_text(MANIFESTS, encoding="utf-8")
    values = dict(enabled=True, token=TOKEN, expected_subscription_id=SUB, workload_dir=tmp_path / "workloads",
                  audit_dir=tmp_path / "audit", loadgen_url="http://loadgen:8080", drain_hold_seconds=0.05,
                  observe_seconds=0.2, observe_poll_seconds=0.02, eviction_retry_seconds=0.02, stop_join_seconds=2.0)
    values.update(over)
    kube = kube or FakeKube()
    return TestClient(runner_main.create_runner_app(RunnerSettings(**values), kube)), kube


def test_health_is_open_and_reports_enabled(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get("/healthz").json()["experimentsEnabled"] is True
    client, _ = make_client(tmp_path, enabled=False)
    assert client.get("/healthz").json()["experimentsEnabled"] is False


@pytest.mark.parametrize("method,path", [
    ("post", "/api/experiments/preflight"), ("post", "/api/experiments/start"), ("get", "/api/experiments/current"),
    ("post", "/api/workloads/a/deploy"), ("delete", "/api/workloads/a"), ("post", "/api/traffic/start"),
    ("get", "/api/experiments/audit"),
])
def test_token_required_missing_401_wrong_403(tmp_path, method, path):
    client, kube = make_client(tmp_path)
    body = {"json": {"scenario": "pod_failure", "targetNode": TARGET, "preflightId": "x", "confirmation": "y"}} if method == "post" else {}
    assert getattr(client, method)(path, **body).status_code == 401
    assert getattr(client, method)(path, headers={"X-Runner-Token": "wrong"}, **body).status_code == 403
    assert getattr(client, method)(path, headers={"X-Runner-Token": TOKEN[:-1]}, **body).status_code == 403
    assert kube.actions == []


def test_stop_requires_token_but_not_enabled_flag(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post("/api/experiments/stop").status_code == 401
    assert client.post("/api/experiments/stop", headers={"X-Runner-Token": "nope"}).status_code == 403
    assert client.post("/api/experiments/stop", headers=H).json()["state"] == "idle"
    disabled, _ = make_client(tmp_path, enabled=False)
    assert disabled.post("/api/experiments/stop", headers=H).status_code == 200


def test_disabled_runner_returns_experiments_disabled(tmp_path):
    client, kube = make_client(tmp_path, enabled=False)
    for method, path in (("post", "/api/experiments/preflight"), ("get", "/api/experiments/current"),
                         ("post", "/api/workloads/a/deploy"), ("post", "/api/traffic/start")):
        r = getattr(client, method)(path, headers=H)
        assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled"
    assert kube.actions == []


def test_missing_token_configuration_is_disabled_not_open(tmp_path):
    client, _ = make_client(tmp_path, token="")
    r = client.get("/api/experiments/current")
    assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled"
    assert client.get("/api/experiments/current", headers={"X-Runner-Token": ""}).status_code == 503


def test_preflight_start_current_stop_flow(tmp_path):
    client, kube = make_client(tmp_path)
    pre = client.post("/api/experiments/preflight", headers=H, json={"scenario": "cordon_drain", "targetNode": TARGET}).json()
    assert pre["ok"] and pre["preflightId"] and pre["expiresAt"] and all({"id", "label", "ok", "detail"} <= set(c) for c in pre["checks"])
    bad = client.post("/api/experiments/start", headers=H, json={
        "scenario": "cordon_drain", "targetNode": TARGET, "preflightId": pre["preflightId"], "confirmation": "yes"})
    assert bad.status_code == 400 and bad.json()["detail"] == "invalid_confirmation"
    ok = client.post("/api/experiments/start", headers=H, json={
        "scenario": "cordon_drain", "targetNode": TARGET, "preflightId": pre["preflightId"],
        "confirmation": f"I CONFIRM {CLUSTER} {TARGET}"})
    assert ok.status_code == 200 and ok.json()["state"] == "running"
    again = client.post("/api/experiments/start", headers=H, json={
        "scenario": "cordon_drain", "targetNode": TARGET, "preflightId": pre["preflightId"],
        "confirmation": f"I CONFIRM {CLUSTER} {TARGET}"})
    assert again.status_code == 409
    current = client.get("/api/experiments/current", headers=H).json()
    assert current["scenario"] == "cordon_drain" and current["phases"] and "deadline" in current
    stopped = client.post("/api/experiments/stop", headers=H).json()
    assert stopped["state"] in ("stopped", "completed") and stopped["rollback"]["status"] == "done"
    assert not kube.nodes[TARGET].unschedulable
    assert client.get("/api/experiments/audit", headers=H).json()


def test_start_with_multiple_nodes_and_wrong_cluster_phrase_rejected(tmp_path):
    client, kube = make_client(tmp_path)
    r = client.post("/api/experiments/preflight", headers=H, json={"scenario": "cordon_drain", "targetNode": [NODES[1], NODES[2]]})
    assert r.status_code == 200 and r.json()["ok"] is False
    r = client.post("/api/experiments/start", headers=H, json={
        "scenario": "cordon_drain", "targetNode": [NODES[1], NODES[2]], "preflightId": r.json()["preflightId"],
        "confirmation": confirmation_phrase(RunnerSettings(cluster_name=CLUSTER), NODES[1])})
    assert r.status_code == 400 and r.json()["detail"] == "invalid_target"
    assert kube.actions == []


def test_vmss_start_returns_501_with_reference(tmp_path):
    client, _ = make_client(tmp_path)
    pre = client.post("/api/experiments/preflight", headers=H, json={"scenario": "chaos_vmss_shutdown", "targetNode": TARGET}).json()
    assert any(c["level"] == "warning" for c in pre["checks"])
    r = client.post("/api/experiments/start", headers=H, json={
        "scenario": "chaos_vmss_shutdown", "targetNode": TARGET, "preflightId": pre["preflightId"],
        "confirmation": f"I CONFIRM {CLUSTER} {TARGET}"})
    assert r.status_code == 501 and "az vmss" in r.json()["reference"] and "explanation" in r.json()


def test_workloads_deploy_only_touches_requested_namespace(tmp_path):
    client, kube = make_client(tmp_path)
    r = client.post("/api/workloads/a/deploy", headers=H)
    assert r.status_code == 200
    applied = [a for a in kube.actions if a[0] == "apply"]
    assert applied == [("apply", "Namespace", "aks-demo-a", None), ("apply", "Deployment", "demo-app", "aks-demo-a"),
                       ("apply", "Service", "demo-app", "aks-demo-a")]
    skipped = " ".join(r.json()["skipped"])
    assert "ClusterRole/do-not-touch" in skipped and "loadgen" in skipped and "aks-demo-b" not in " ".join(r.json()["applied"])
    kube.actions.clear()
    r = client.delete("/api/workloads/b", headers=H)
    assert r.status_code == 200
    assert kube.actions == [("delete_manifest", "Deployment", "demo-app")]  # namespace itself is kept
    assert client.post("/api/workloads/c/deploy", headers=H).status_code == 404
    assert client.post("/api/workloads/..%2Ftools/deploy", headers=H).status_code == 404


def test_workloads_missing_dir_and_empty(tmp_path):
    client, _ = make_client(tmp_path, workload_dir=tmp_path / "nope")
    r = client.post("/api/workloads/a/deploy", headers=H)
    assert r.status_code == 404 and r.json()["detail"] == "manifest_dir_not_found"


def test_traffic_proxy_to_loadgen(tmp_path, monkeypatch):
    calls = []

    def fake_post(url, **kw):
        calls.append(url)
        return httpx.Response(200, json={"running": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(runner_main.httpx, "post", fake_post)
    client, _ = make_client(tmp_path)
    assert client.post("/api/traffic/start", headers=H).json() == {"running": True}
    client.post("/api/traffic/stop", headers=H)
    assert calls == ["http://loadgen:8080/control/start", "http://loadgen:8080/control/stop"]
    monkeypatch.setattr(runner_main.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("x")))
    assert client.post("/api/traffic/start", headers=H).status_code == 502
