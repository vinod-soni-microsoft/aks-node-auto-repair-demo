"""experiment-runner / dashboard-api safety: tokens, disabled mode, confirmation phrase, proxy behaviour, read-only identity."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import BACKEND, ROOT, wait_for
from app.config import Settings
from app.main import create_app
from runner.config import RunnerSettings
from runner.main import create_runner_app

TOKEN = "unit-test-token-0123456789abcdef"
CLUSTER = "aks-autorepair-demo"

PRIVILEGED = [
    ("post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": "n"}),
    ("post", "/api/experiments/start", {"scenario": "pod_failure", "targetNode": "n", "preflightId": "x", "confirmation": "x"}),
    ("get", "/api/experiments/current", None),
    ("get", "/api/experiments/audit", None),
    ("post", "/api/workloads/a/deploy", None),
    ("delete", "/api/workloads/a", None),
    ("post", "/api/traffic/start", None),
    ("post", "/api/traffic/stop", None),
]


def runner_client(fakes, scratch: Path, *, enabled: bool = True, token: str = TOKEN) -> TestClient:
    settings = RunnerSettings(
        enabled=enabled, token=token, expected_subscription_id=fakes.SUB, audit_dir=scratch / "audit",
        workload_dir=ROOT / "kubernetes" / "workloads", drain_hold_seconds=0.2, observe_seconds=1, observe_poll_seconds=0.1,
    )
    return TestClient(create_runner_app(settings, kube=fakes.FakeKube()), raise_server_exceptions=False)


def call(client: TestClient, method: str, url: str, body=None, token: str | None = None):
    headers = {"X-Runner-Token": token} if token is not None else {}
    return client.request(method.upper(), url, json=body, headers=headers)


# ------------------------------------------------------------------------------------------ disabled / token
@pytest.mark.parametrize("method,url,body", PRIVILEGED, ids=[f"{m} {u}" for m, u, _ in PRIVILEGED])
def test_runner_refuses_everything_when_experiments_are_disabled_even_with_the_right_token(fakes, scratch, method, url, body):
    client = runner_client(fakes, scratch, enabled=False)
    for token in (None, "wrong", TOKEN):
        r = call(client, method, url, body, token)
        assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled", (token, r.text)


@pytest.mark.parametrize("method,url,body", PRIVILEGED, ids=[f"{m} {u}" for m, u, _ in PRIVILEGED])
def test_runner_refuses_when_no_token_is_configured(fakes, scratch, method, url, body):
    client = runner_client(fakes, scratch, enabled=True, token="")
    for token in (None, "", "anything", TOKEN):
        r = call(client, method, url, body, token)
        assert r.status_code == 503, (token, r.text)
        assert r.json()["detail"] == "experiments_disabled"


@pytest.mark.parametrize("method,url,body", PRIVILEGED, ids=[f"{m} {u}" for m, u, _ in PRIVILEGED])
def test_runner_requires_the_exact_token(fakes, scratch, method, url, body):
    client = runner_client(fakes, scratch)
    assert call(client, method, url, body).status_code == 401
    assert call(client, method, url, body, "").status_code == 401
    for wrong in ("wrong", TOKEN[:-1], TOKEN + "x", TOKEN.upper(), f" {TOKEN}", f"{TOKEN} ", "Bearer " + TOKEN):
        r = call(client, method, url, body, wrong)
        assert r.status_code == 403, f"{wrong!r}: {r.status_code}"
        assert r.json()["detail"] == "invalid_runner_token"
        assert TOKEN not in r.text


def test_runner_accepts_the_right_token_and_stop_is_authenticated_but_always_allowed(fakes, scratch):
    client = runner_client(fakes, scratch)
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": fakes.NODES[1]}, TOKEN)
    assert pre.status_code == 200 and pre.json()["ok"] is True
    assert call(client, "post", "/api/experiments/stop").status_code == 401
    assert call(client, "post", "/api/experiments/stop", token="nope").status_code == 403
    assert call(client, "post", "/api/experiments/stop", token=TOKEN).status_code == 200
    assert call(client, "post", "/api/experiments/stop", token=TOKEN).status_code == 200  # idempotent
    disabled = runner_client(fakes, scratch, enabled=False)
    stop = call(disabled, "post", "/api/experiments/stop", token=TOKEN)
    assert stop.status_code == 200 and stop.json()["state"] == "idle"


def test_runner_never_leaks_or_logs_the_token(fakes, scratch, caplog, capsys):
    client = runner_client(fakes, scratch)
    caplog.set_level("DEBUG")
    r = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": "x"}, "attacker-guess")
    assert r.status_code == 403
    call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": fakes.NODES[1]}, TOKEN)
    out = capsys.readouterr()
    haystack = "\n".join([caplog.text, out.out, out.err])
    audit = "\n".join(p.read_text(encoding="utf-8") for p in (scratch / "audit").glob("*.jsonl")) if (scratch / "audit").exists() else ""
    assert TOKEN not in haystack + audit and "attacker-guess" not in haystack + audit
    assert "auth_failed" in audit, "failed authentication must be audited"
    assert TOKEN not in repr(RunnerSettings(enabled=True, token=TOKEN))
    assert TOKEN not in repr(Settings(runner_token=TOKEN))


def test_runner_healthz_is_unauthenticated_but_reveals_nothing_sensitive(fakes, scratch):
    body = runner_client(fakes, scratch).get("/healthz").json()
    assert set(body) == {"status", "version", "experimentsEnabled"}


def test_token_comparison_is_constant_time_and_no_secret_is_hardcoded():
    main = (BACKEND / "runner" / "main.py").read_text(encoding="utf-8")
    assert "hmac.compare_digest" in main
    assert not re.search(r"==\s*ctx\.settings\.token|settings\.token\s*==", main)
    engine = (BACKEND / "runner" / "engine.py").read_text(encoding="utf-8")
    assert "hmac.compare_digest" in engine, "confirmation phrase comparison"


# ------------------------------------------------------------------------------------------ confirmation phrase
def start_payload(preflight: dict, node: str, phrase: str, scenario: str = "pod_failure") -> dict:
    return {"scenario": scenario, "targetNode": node, "preflightId": preflight["preflightId"], "confirmation": phrase}


def test_confirmation_phrase_must_match_exactly(fakes, scratch):
    client = runner_client(fakes, scratch)
    node = fakes.NODES[1]
    exact = f"I CONFIRM {CLUSTER} {node}"
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": node}, TOKEN).json()
    assert pre["ok"] and pre["confirmationPhrase"] == exact
    wrong = [
        "", exact.lower(), exact.upper(), exact + " ", " " + exact, exact.replace(" ", "  "), exact.replace(" ", "\t"),
        f"I CONFIRM {CLUSTER}", f"I CONFIRM {node}", f"I CONFIRM {CLUSTER} {fakes.NODES[2]}", f"I CONFIRM other-cluster {node}",
        exact + "\n", exact.replace("I", "\u0406", 1), exact[:-1], exact + "x", f"{exact};{exact}",
    ]
    for phrase in wrong:
        r = call(client, "post", "/api/experiments/start", start_payload(pre, node, phrase), TOKEN)
        assert r.status_code == 400 and r.json()["detail"] == "invalid_confirmation", f"{phrase!r} -> {r.status_code} {r.text}"
        assert r.json()["expected"] == exact
    # wrong phrases must not burn the preflight: the exact phrase then starts the experiment
    ok = call(client, "post", "/api/experiments/start", start_payload(pre, node, exact), TOKEN)
    assert ok.status_code == 200, ok.text
    wait_for(lambda: call(client, "get", "/api/experiments/current", token=TOKEN).json()["state"] in {"completed", "failed", "stopped"},
             what="experiment to finish")
    # a preflight is single-use
    again = call(client, "post", "/api/experiments/start", start_payload(pre, node, exact), TOKEN)
    assert again.status_code in (400, 409) and again.json()["detail"] in {"preflight_already_used", "invalid_preflight"}


def test_start_without_a_valid_matching_passing_preflight_is_rejected(fakes, scratch):
    client = runner_client(fakes, scratch)
    node, other = fakes.NODES[1], fakes.NODES[2]
    phrase = lambda n: f"I CONFIRM {CLUSTER} {n}"  # noqa: E731
    r = call(client, "post", "/api/experiments/start", start_payload({"preflightId": "missing"}, node, phrase(node)), TOKEN)
    assert r.status_code == 400 and r.json()["detail"] == "invalid_preflight"
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": node}, TOKEN).json()
    # a preflight for node A cannot authorise node B, nor another scenario
    r = call(client, "post", "/api/experiments/start", start_payload(pre, other, phrase(other)), TOKEN)
    assert r.status_code == 400 and r.json()["detail"] == "preflight_mismatch_or_failed"
    r = call(client, "post", "/api/experiments/start", start_payload(pre, node, phrase(node), "cordon_drain"), TOKEN)
    assert r.status_code == 400 and r.json()["detail"] == "preflight_mismatch_or_failed"
    # unsafe targets: node hosting a tools pod, unknown node
    for bad in (fakes.NODES[0], "ghost"):
        failing = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": bad}, TOKEN).json()
        assert failing["ok"] is False
        r = call(client, "post", "/api/experiments/start", start_payload(failing, bad, phrase(bad)), TOKEN)
        assert r.status_code == 400 and r.json()["detail"] == "preflight_mismatch_or_failed"


def test_subscription_and_cluster_mismatch_block_preflight(fakes, scratch):
    settings = RunnerSettings(enabled=True, token=TOKEN, expected_subscription_id="99999999-9999-9999-9999-999999999999",
                              audit_dir=scratch / "audit")
    client = TestClient(create_runner_app(settings, kube=fakes.FakeKube()))
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": fakes.NODES[1]}, TOKEN).json()
    assert pre["ok"] is False
    assert next(c for c in pre["checks"] if c["id"] == "subscription")["ok"] is False
    unconfigured = RunnerSettings(enabled=True, token=TOKEN, expected_subscription_id="", audit_dir=scratch / "audit2")
    client = TestClient(create_runner_app(unconfigured, kube=fakes.FakeKube()))
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": fakes.NODES[1]}, TOKEN).json()
    assert pre["ok"] is False, "EXPECTED_SUBSCRIPTION_ID must be configured"
    foreign = fakes.FakeKube(sub="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    settings = RunnerSettings(enabled=True, token=TOKEN, expected_subscription_id=fakes.SUB, audit_dir=scratch / "audit3")
    client = TestClient(create_runner_app(settings, kube=foreign))
    pre = call(client, "post", "/api/experiments/preflight", {"scenario": "pod_failure", "targetNode": fakes.NODES[1]}, TOKEN).json()
    assert pre["ok"] is False and next(c for c in pre["checks"] if c["id"] == "subscription")["ok"] is False


def test_unsupported_destructive_scenarios_need_explicit_opt_in(fakes, scratch):
    client = runner_client(fakes, scratch)
    node = fakes.NODES[2]
    kubelet = call(client, "post", "/api/experiments/preflight", {"scenario": "node_kubelet_stop", "targetNode": node}, TOKEN).json()
    assert kubelet["ok"] is False
    assert next(c for c in kubelet["checks"] if c["id"] == "kubelet_fault_enabled")["ok"] is False
    r = call(client, "post", "/api/experiments/start",
             start_payload(kubelet, node, f"I CONFIRM {CLUSTER} {node}", "node_kubelet_stop"), TOKEN)
    assert r.status_code in (400, 412)
    assert call(client, "post", "/api/experiments/preflight", {"scenario": "format_c", "targetNode": node}, TOKEN).json()["ok"] is False


# ------------------------------------------------------------------------------------------ dashboard-api side
class Capture(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *args):  # noqa: D401
        pass

    def _reply(self, payload: dict, code: int = 200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            return self._reply({"status": "ok", "experimentsEnabled": True})
        Capture.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        self._reply({"state": "idle"})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        Capture.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        self._reply({"ok": True})


@pytest.fixture
def upstream():
    Capture.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Capture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def dashboard(scratch: Path, runner_url: str = "", token: str = "") -> TestClient:
    return TestClient(create_app(Settings(event_store_dir=scratch / "e", recordings_dir=scratch / "r", live_enabled=False,
                                          runner_url=runner_url, runner_token=token, cors_origins=("http://localhost:5173",))))


def test_dashboard_proxy_uses_its_own_token_and_ignores_the_callers(scratch, upstream):
    client = dashboard(scratch, upstream, "proxy-secret-token")
    r = client.post("/api/experiments/preflight", json={"scenario": "pod_failure", "targetNode": "n"},
                    headers={"X-Runner-Token": "attacker-supplied"})
    assert r.status_code == 200
    forwarded = Capture.seen[-1]["headers"]
    assert forwarded["x-runner-token"] == "proxy-secret-token"
    assert "attacker-supplied" not in json.dumps(Capture.seen)
    # the runner token is never reflected to browsers
    assert "proxy-secret-token" not in r.text and "x-runner-token" not in {k.lower() for k in r.headers}
    cfg = client.get("/api/config")
    assert "proxy-secret-token" not in cfg.text and cfg.json()["experimentsEnabled"] is True


def test_dashboard_proxy_is_disabled_without_token_or_runner(scratch, upstream):
    no_token = dashboard(scratch, upstream, "")
    r = no_token.post("/api/experiments/start", json={"scenario": "pod_failure", "targetNode": "n", "preflightId": "x", "confirmation": "x"})
    assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled"
    assert not [s for s in Capture.seen if s["path"].startswith("/api/")], "nothing may be forwarded without a configured token"
    no_runner = dashboard(scratch, "", "token")
    assert no_runner.post("/api/workloads/a/deploy").status_code == 503
    dead = dashboard(scratch, "http://127.0.0.1:9", "token")
    r = dead.post("/api/traffic/start")
    assert r.status_code == 503 and r.json()["detail"] == "experiments_disabled"
    assert dead.get("/api/config").json()["readOnly"] is True


def test_dashboard_api_has_no_write_surface_towards_kubernetes_and_cors_is_not_open(scratch):
    pattern = re.compile(r"\.(?:create|delete|patch|replace|connect)_(?:namespaced_|cluster_|node_|pod_)?\w*\(")
    offenders = {p.name: pattern.findall(p.read_text(encoding="utf-8")) for p in (BACKEND / "app").rglob("*.py")}
    assert not {k: v for k, v in offenders.items() if v}, offenders
    client = dashboard(scratch)
    evil = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers
    preflight = client.options("/api/experiments/start", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-runner-token"})
    assert preflight.headers.get("access-control-allow-origin") != "*"
    assert "evil.example" not in preflight.headers.get("access-control-allow-origin", "")
    ok = client.options("/api/experiments/start", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "x-runner-token" not in ok.headers.get("access-control-allow-headers", "").lower()


def test_live_mode_never_falls_back_to_simulation_without_a_cluster(scratch):
    client = dashboard(scratch)
    assert client.get("/api/config").json()["liveAvailable"] is False
    for path in ("overview", "nodes", "pods", "events", "metrics", "timeline", "lifecycle", "events/export"):
        r = client.get(f"/api/{path}?mode=live")
        assert r.status_code == 503 and r.json()["detail"] == "live_unavailable", path
    assert client.post("/api/report", json={"mode": "live", "format": "json"}).status_code == 503
    assert client.post("/api/recordings", json={"mode": "live", "name": "x"}).status_code == 503


def test_runner_does_not_forge_kubernetes_events():
    for name in ("engine.py", "kube.py", "workloads.py"):
        text = (BACKEND / "runner" / name).read_text(encoding="utf-8")
        assert not re.search(r"create_namespaced_event|CoreV1Event|V1Event\(|events\.k8s\.io", text), name
