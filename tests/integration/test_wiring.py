"""sample-app + load generator + dashboard-api wired together locally (real processes, real HTTP).

The dashboard-api is run in-process with a *fake* Kubernetes collector (test double) because availability counters are only
read in live mode; everything between sample-app, loadgen and the backend metrics path is real.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import PY, ROOT, free_port, wait_for, wait_http

sys.path.insert(0, str(ROOT / "tests" / "fakes"))
from live_collector import build_collector  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def make_client(fakes, scratch: Path, loadgen_url: str) -> TestClient:
    settings = Settings(
        subscription_name="TEST DOUBLE", event_store_dir=scratch / "events", recordings_dir=scratch / "recordings",
        loadgen_url=loadgen_url, live_enabled=True, stream_interval=0.05, cors_origins=(),
    )
    app = create_app(settings)
    app.state.ctx.set_collector(build_collector(fakes))
    return TestClient(app)


@pytest.fixture
def stack(spawn, fakes, scratch):
    app_port, lg_port = free_port(), free_port()
    sample = spawn(
        "sample-app", [PY, "app.py"], ROOT / "sample-app",
        {"PORT": str(app_port), "POD_NAME": "it-pod", "NODE_NAME": "it-node", "SCENARIO": "a", "DRAIN_SECONDS": "0"},
        ready=f"http://127.0.0.1:{app_port}/healthz",
    )
    target = f"http://127.0.0.1:{app_port}/"
    loadgen = spawn(
        "loadgen",
        [PY, "loadgen.py", "--targets", f"a={target},b={target}", "--rps", "20", "--timeout", "1",
         "--host", "127.0.0.1", "--port", str(lg_port)],
        ROOT / "load-testing", ready=f"http://127.0.0.1:{lg_port}/healthz",
    )
    lg_url = f"http://127.0.0.1:{lg_port}"
    client = make_client(fakes, scratch, lg_url)
    return {"sample": sample, "loadgen": loadgen, "lg_url": lg_url, "client": client, "app_port": app_port}


def test_availability_is_computed_from_real_counters_then_drops_when_the_app_dies(stack):
    client: TestClient = stack["client"]

    # 1) healthy sample app: real requests flow, availability is derived from counters
    def healthy():
        m = client.get("/api/metrics?mode=live&window=60").json()
        a = m["targets"]["a"]
        return m if a["total"] >= 20 else None

    m = wait_for(healthy, what="loadgen to record requests against the sample app")
    a, b = m["targets"]["a"], m["targets"]["b"]
    assert m["source"] == "live" and m.get("unavailableReason") is None
    assert a["success"] == a["total"] and a["failed"] == 0
    assert a["availabilityPct"] == 100.0 and b["availabilityPct"] == 100.0
    assert a["statusCodes"]["200"] == a["success"]
    assert "it-pod" in a["podsSeen"] and a["podsSeen"]["it-pod"]["node"] == "it-node"
    assert a["avgLatencyMs"] is not None

    # the backend must recompute from the counters, i.e. agree with the loadgen raw numbers at a later point in time
    raw = httpx.get(f"{stack['lg_url']}/stats", params={"window": 60}).json()["targets"]["a"]
    assert raw["total"] >= a["total"]
    overview = client.get("/api/overview?mode=live&window=60").json()
    assert overview["source"] == "live" and overview["availability"]["a"] == 100.0
    assert overview["http"]["successRatePct"] == 100.0 and overview["http"]["failureRatePct"] == 0.0

    # 2) kill the sample app: failures are counted, availability falls below 100 and is NOT hidden
    stack["sample"].stop()

    def degraded():
        t = client.get("/api/metrics?mode=live&window=60").json()["targets"]["a"]
        return t if t["failed"] >= 5 else None

    t = wait_for(degraded, timeout=30, what="failed requests after the sample app was killed")
    assert t["total"] == t["success"] + t["failed"]
    assert t["availabilityPct"] == round(t["success"] / t["total"] * 100, 3)
    assert 0 <= t["availabilityPct"] < 100
    assert t["statusCodes"]["error"] + t["statusCodes"]["timeout"] >= t["failed"] - t["statusCodes"].get("503", 0)
    overview = client.get("/api/overview?mode=live&window=60").json()
    assert overview["availability"]["a"] < 100
    assert overview["http"]["failureRatePct"] > 0
    assert overview["http"]["successRatePct"] + overview["http"]["failureRatePct"] == pytest.approx(100.0, abs=0.01)


def test_no_requests_means_null_availability_never_100(spawn, fakes, scratch):
    lg_port = free_port()
    spawn(
        "idle-loadgen",
        [PY, "loadgen.py", "--targets", "a=http://127.0.0.1:9/,b=http://127.0.0.1:9/", "--no-autostart",
         "--host", "127.0.0.1", "--port", str(lg_port)],
        ROOT / "load-testing", ready=f"http://127.0.0.1:{lg_port}/healthz",
    )
    client = make_client(fakes, scratch, f"http://127.0.0.1:{lg_port}")
    m = client.get("/api/metrics?mode=live").json()
    for key in ("a", "b"):
        assert m["targets"][key]["total"] == 0
        assert m["targets"][key]["availabilityPct"] is None
    o = client.get("/api/overview?mode=live").json()
    assert o["availability"] == {"a": None, "b": None}
    assert o["http"]["successRatePct"] is None and o["http"]["failureRatePct"] is None
    assert m["running"] is False


def test_unreachable_loadgen_is_reported_not_faked(fakes, scratch):
    client = make_client(fakes, scratch, f"http://127.0.0.1:{free_port()}")
    m = client.get("/api/metrics?mode=live").json()
    assert m["unavailableReason"] and "loadgen" in m["unavailableReason"].lower()
    assert m["targets"]["a"]["availabilityPct"] is None
    assert client.get("/api/overview?mode=live").json()["availability"] == {"a": None, "b": None}
    # without a configured URL the same honest answer applies
    unconfigured = make_client(fakes, scratch, "")
    assert unconfigured.get("/api/metrics?mode=live").json()["targets"]["b"]["availabilityPct"] is None


def test_loadgen_control_stop_start_keeps_counters_honest(stack):
    lg = stack["lg_url"]
    wait_for(lambda: httpx.get(f"{lg}/stats").json()["targets"]["a"]["total"] >= 10, what="initial traffic")
    assert httpx.post(f"{lg}/control/stop").status_code == 200
    time.sleep(1.0)
    before = httpx.get(f"{lg}/stats").json()
    assert before["running"] is False
    time.sleep(1.0)
    after = httpx.get(f"{lg}/stats").json()
    assert after["targets"]["a"]["total"] == before["targets"]["a"]["total"]  # stopped means no new requests
    assert httpx.post(f"{lg}/control/start").status_code == 200
    wait_for(lambda: httpx.get(f"{lg}/stats").json()["targets"]["a"]["total"] > after["targets"]["a"]["total"], what="restart")
    wait_http(f"{lg}/healthz")
