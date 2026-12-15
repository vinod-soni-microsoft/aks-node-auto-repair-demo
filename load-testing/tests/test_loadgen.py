import asyncio
import os
import sys

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import loadgen  # noqa: E402


def make_target(pod="pod-1", node="node-1", behaviour=None):
    """Tiny stand-in for the sample app; `behaviour` can switch it into failure modes."""
    mode = {"v": "ok"}

    async def root(_req):
        if mode["v"] == "503":
            return web.json_response({"error": "down"}, status=503)
        if mode["v"] == "hang":
            await asyncio.sleep(0.6)
        return web.json_response({"pod": pod, "node": node})

    app = web.Application()
    app.router.add_get("/", root)
    return app, mode


# --- pure stats ---------------------------------------------------------
def test_percentile_nearest_rank():
    assert loadgen.percentile([], 95) is None
    assert loadgen.percentile([5.0], 95) == 5.0
    assert loadgen.percentile([float(i) for i in range(1, 101)], 95) == 95.0


def test_stats_empty_availability_is_null():
    snap = loadgen.TargetStats().snapshot(1000.0, 300)
    assert snap["total"] == 0
    assert snap["availabilityPct"] is None
    assert snap["avgLatencyMs"] is None and snap["p95LatencyMs"] is None
    assert snap["series"] == []
    assert snap["statusCodes"] == {"200": 0, "503": 0, "timeout": 0, "error": 0}


def test_stats_window_series_and_latency():
    s = loadgen.TargetStats()
    for lat in (10, 20, 30, 40):
        s.record(1000.5, ok=True, status="200", latency_ms=lat, pod="p", node="n")
    s.record(1001.1, ok=False, status="503")
    s.record(1001.2, ok=False, status="timeout")
    s.record(900.0, ok=True, status="200", latency_ms=500, pod="old", node="n0")

    snap = s.snapshot(1001.9, 10)  # window excludes the t=900 sample
    assert (snap["total"], snap["success"], snap["failed"]) == (6, 4, 2)
    assert snap["availabilityPct"] == pytest.approx(66.667, abs=0.001)
    assert snap["avgLatencyMs"] == 25.0
    assert snap["p95LatencyMs"] == 40.0
    assert snap["statusCodes"]["200"] == 4 and snap["statusCodes"]["503"] == 1
    assert snap["statusCodes"]["timeout"] == 1
    assert snap["podsSeen"] == {"p": {"node": "n", "count": 4}}
    assert [b["total"] for b in snap["series"]] == [4, 2]
    assert snap["series"][1]["avgLatencyMs"] is None
    assert snap["series"][0]["t"].endswith("Z")

    wide = s.snapshot(1001.9, 300)
    assert wide["total"] == 7 and "old" in wide["podsSeen"]


def test_ring_buffer_evicts_old_buckets():
    s = loadgen.TargetStats(series_seconds=10)
    for sec in range(100, 130):
        s.record(float(sec), ok=True, status="200", latency_ms=1.0)
    assert len(s.buckets) == 10
    assert s.lifetime_total == 30


# --- end to end against a local aiohttp server -------------------------
async def test_generator_counts_real_requests():
    app, _ = make_target(pod="pod-a", node="node-x")
    async with TestServer(app) as srv:
        url = f"http://127.0.0.1:{srv.port}/"
        gen = loadgen.LoadGenerator({"a": url}, rps=40, timeout_seconds=2)
        await gen.start()
        await asyncio.sleep(1.5)
        await gen.stop()
        rep = gen.report(60)
    t = rep["targets"]["a"]
    assert rep["running"] is False and rep["startedAt"]
    assert t["total"] >= 20
    assert t["success"] == t["total"] and t["failed"] == 0
    assert t["availabilityPct"] == 100.0
    assert t["avgLatencyMs"] is not None and t["avgLatencyMs"] > 0
    assert t["p95LatencyMs"] >= t["avgLatencyMs"] * 0.5
    assert t["podsSeen"]["pod-a"]["node"] == "node-x"
    assert t["podsSeen"]["pod-a"]["count"] == t["success"]
    assert sum(b["total"] for b in t["series"]) == t["total"]


async def test_window_logger_emits_json_lines_for_log_analytics(capsys):
    app, _ = make_target()
    async with TestServer(app) as srv:
        gen = loadgen.LoadGenerator({"a": f"http://127.0.0.1:{srv.port}/"}, rps=40, timeout_seconds=2)
        await gen.start()
        task = asyncio.create_task(loadgen.window_logger(gen, 1))
        await asyncio.sleep(2.3)
        task.cancel()
        await gen.stop()
    import json
    lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if ln.startswith("{")]
    assert lines and all(ln["msg"] == "loadgen_window" and ln["target"] == "a" for ln in lines)
    assert any(ln["total"] > 0 and ln["failed"] == 0 for ln in lines)


async def test_hostname_targets_resolve_concurrently():
    # Regression: DNS caching disabled via ttl_dns_cache=0 raised KeyError under concurrency (aiohttp 3.8).
    app, _ = make_target()
    async with TestServer(app, host="127.0.0.1") as srv:
        gen = loadgen.LoadGenerator({"a": f"http://localhost:{srv.port}/"}, rps=100, timeout_seconds=2)
        await gen.start()
        await asyncio.sleep(1.0)
        await gen.stop()
        t = gen.report(60)["targets"]["a"]
    assert t["total"] > 20
    assert t["failed"] == 0, t["statusCodes"]


async def test_target_goes_down_failures_counted():
    app, _ = make_target()
    srv = TestServer(app)
    await srv.start_server()
    url = f"http://127.0.0.1:{srv.port}/"
    gen = loadgen.LoadGenerator({"a": url}, rps=40, timeout_seconds=1)
    await gen.start()
    await asyncio.sleep(1.0)
    before = gen.report(60)["targets"]["a"]
    assert before["failed"] == 0 and before["success"] > 0

    await srv.close()  # target disappears (connection refused)
    await asyncio.sleep(1.0)
    await gen.stop()
    after = gen.report(60)["targets"]["a"]

    assert after["failed"] > 10
    assert after["statusCodes"]["error"] + after["statusCodes"]["timeout"] == after["failed"]
    assert after["success"] >= before["success"]
    assert after["availabilityPct"] < 100.0
    assert after["total"] == after["success"] + after["failed"]


async def test_http_503_and_timeout_classified():
    app, mode = make_target()
    async with TestServer(app) as srv:
        gen = loadgen.LoadGenerator({"a": f"http://127.0.0.1:{srv.port}/"}, rps=20, timeout_seconds=0.3)
        await gen.start()
        mode["v"] = "503"
        await asyncio.sleep(0.8)
        mode["v"] = "hang"
        await asyncio.sleep(1.2)
        await gen.stop()
        t = gen.report(60)["targets"]["a"]
    assert t["statusCodes"]["503"] > 0
    assert t["statusCodes"]["timeout"] > 0
    assert t["failed"] == t["statusCodes"]["503"] + t["statusCodes"]["timeout"]


# --- HTTP control API ----------------------------------------------------
async def test_control_api():
    target_app, _ = make_target(pod="pod-b", node="node-y")
    async with TestServer(target_app) as target:
        gen = loadgen.LoadGenerator({"a": f"http://127.0.0.1:{target.port}/",
                                     "b": f"http://127.0.0.1:{target.port}/"}, rps=20)
        async with TestClient(TestServer(loadgen.make_app(gen))) as client:
            assert (await client.get("/healthz")).status == 200

            r = await client.get("/stats?window=300")
            body = await r.json()
            assert body["running"] is False and body["startedAt"] is None
            assert set(body["targets"]) == {"a", "b"}
            assert body["targets"]["a"]["availabilityPct"] is None  # no requests -> null

            r = await client.post("/control/config", json={"rps": 30, "timeoutSeconds": 1.5})
            assert (await r.json()) == {"running": False, "rps": 30, "timeoutSeconds": 1.5}
            assert (await client.post("/control/config", json={"rps": -1})).status == 400
            assert (await client.post("/control/config", json={"rps": "fast"})).status == 400
            assert (await client.post("/control/config", data="not json")).status == 400
            assert (await client.get("/stats?window=abc")).status == 400
            assert (await client.get("/stats?window=999999")).status == 400

            assert (await (await client.post("/control/start")).json())["running"] is True
            await client.post("/control/start")  # idempotent
            await asyncio.sleep(1.0)
            body = await (await client.get("/stats?window=60")).json()
            assert body["running"] is True and body["startedAt"]
            assert body["targets"]["b"]["total"] > 5
            assert "pod-b" in body["targets"]["b"]["podsSeen"]

            assert (await (await client.post("/control/stop")).json())["running"] is False
            frozen = (await (await client.get("/stats")).json())["targets"]["a"]["total"]
            await asyncio.sleep(0.4)
            assert (await (await client.get("/stats")).json())["targets"]["a"]["total"] == frozen

            await client.post("/control/reset")
            assert (await (await client.get("/stats")).json())["targets"]["a"]["total"] == 0


def test_parse_targets():
    assert loadgen.parse_targets("a=http://x:1, b=http://y/") == {"a": "http://x:1", "b": "http://y/"}
    with pytest.raises(ValueError):
        loadgen.parse_targets("nonsense")
