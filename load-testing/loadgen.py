"""Asyncio/aiohttp load generator for the AKS node auto-repair demo.

Implements docs/DESIGN-CONTRACT.md section 5:
  GET  /stats?window=300      per-target aggregates + per-second series (real measurements only)
  POST /control/start|stop    start/stop traffic
  POST /control/config        {"rps": n, "timeoutSeconds": n}
  GET  /healthz
Extra (not in the contract): POST /control/reset clears all counters.

Definitions
  * success      = HTTP 2xx response within the timeout.
  * failed       = any other outcome (non-2xx status, timeout, connection error).
  * availability = success / total over the window, null when there were no requests.
  * latency      = measured wall-clock time of *successful* requests (ms); null when none.
  * Requests are accounted in the one-second bucket in which they completed.

Local CLI:  python loadgen.py --targets a=http://localhost:8081 --rps 5
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Optional

import aiohttp
from aiohttp import web

DEFAULT_TARGETS = (
    "a=http://demo-app.aks-demo-a.svc.cluster.local/,"
    "b=http://demo-app.aks-demo-b.svc.cluster.local/"
)
SERIES_SECONDS = 3600
MAX_LATENCY_SAMPLES_PER_BUCKET = 1000
BASE_STATUS_KEYS = ("200", "503", "timeout", "error")
MAX_RPS = 500.0
MAX_TIMEOUT = 30.0
MAX_INFLIGHT_PER_TARGET = 2000

log = logging.getLogger("loadgen")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def percentile(values: list[float], pct: float) -> Optional[float]:
    """Nearest-rank percentile; None for no samples."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def _round(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 2)


class Bucket:
    __slots__ = ("total", "success", "failed", "lat_sum", "lat_count", "latencies", "status", "pods")

    def __init__(self) -> None:
        self.total = 0
        self.success = 0
        self.failed = 0
        self.lat_sum = 0.0
        self.lat_count = 0
        self.latencies: list[float] = []
        self.status: dict[str, int] = {}
        self.pods: dict[str, list] = {}  # pod -> [node, count]


class TargetStats:
    """Per-second ring buffer of request outcomes for one target."""

    def __init__(self, series_seconds: int = SERIES_SECONDS) -> None:
        self.series_seconds = series_seconds
        self.buckets: dict[int, Bucket] = {}
        self.order: deque[int] = deque()
        self.lifetime_total = 0

    def reset(self) -> None:
        self.buckets.clear()
        self.order.clear()
        self.lifetime_total = 0

    def record(self, now: float, *, ok: bool, status: str, latency_ms: Optional[float] = None,
               pod: Optional[str] = None, node: Optional[str] = None) -> None:
        sec = int(now)
        b = self.buckets.get(sec)
        if b is None:
            b = self.buckets[sec] = Bucket()
            self.order.append(sec)
            while self.order and self.order[0] <= sec - self.series_seconds:
                self.buckets.pop(self.order.popleft(), None)
        b.total += 1
        self.lifetime_total += 1
        b.status[status] = b.status.get(status, 0) + 1
        if ok:
            b.success += 1
            if latency_ms is not None:
                b.lat_sum += latency_ms
                b.lat_count += 1
                if len(b.latencies) < MAX_LATENCY_SAMPLES_PER_BUCKET:
                    b.latencies.append(latency_ms)
        else:
            b.failed += 1
        if pod:
            entry = b.pods.setdefault(pod, [node or "", 0])
            if node:
                entry[0] = node
            entry[1] += 1

    def snapshot(self, now: float, window: int) -> dict:
        lo = int(now) - window + 1
        total = success = failed = lat_count = 0
        lat_sum = 0.0
        lats: list[float] = []
        status = {k: 0 for k in BASE_STATUS_KEYS}
        pods: dict[str, dict] = {}
        series = []
        for sec in sorted(s for s in self.buckets if s >= lo):
            b = self.buckets[sec]
            total += b.total
            success += b.success
            failed += b.failed
            lat_sum += b.lat_sum
            lat_count += b.lat_count
            lats.extend(b.latencies)
            for k, v in b.status.items():
                status[k] = status.get(k, 0) + v
            for pod, (node, count) in b.pods.items():
                p = pods.setdefault(pod, {"node": node, "count": 0})
                p["node"] = node or p["node"]
                p["count"] += count
            series.append({
                "t": iso(sec),
                "total": b.total,
                "success": b.success,
                "failed": b.failed,
                "avgLatencyMs": _round(b.lat_sum / b.lat_count) if b.lat_count else None,
                "p95LatencyMs": _round(percentile(b.latencies, 95)),
            })
        return {
            "total": total,
            "success": success,
            "failed": failed,
            "availabilityPct": round(success / total * 100.0, 3) if total else None,
            "avgLatencyMs": _round(lat_sum / lat_count) if lat_count else None,
            "p95LatencyMs": _round(percentile(lats, 95)),
            "statusCodes": status,
            "podsSeen": pods,
            "series": series,
        }


class LoadGenerator:
    def __init__(self, targets: dict[str, str], rps: float = 5.0, timeout_seconds: float = 2.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.targets = dict(targets)
        self.rps = float(rps)
        self.timeout_seconds = float(timeout_seconds)
        self.clock = clock
        self.stats = {name: TargetStats() for name in self.targets}
        self.running = False
        self.started_at: Optional[float] = None
        self._tasks: list[asyncio.Task] = []
        self._inflight: set[asyncio.Task] = set()
        self._session: Optional[aiohttp.ClientSession] = None

    # --- control -------------------------------------------------------
    async def start(self) -> None:
        if self.running:
            return
        # New connection per request so traffic follows Service endpoint changes.
        self._session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=0, force_close=True, use_dns_cache=False),
            cookie_jar=aiohttp.DummyCookieJar(),
        )
        self.running = True
        self.started_at = self.clock()
        self._tasks = [asyncio.create_task(self._loop(n, u)) for n, u in self.targets.items()]

    async def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        pending = list(self._inflight)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self._session:
            await self._session.close()
            self._session = None

    def configure(self, rps: Optional[float] = None, timeout_seconds: Optional[float] = None) -> None:
        if rps is not None:
            if not (0 < rps <= MAX_RPS):
                raise ValueError(f"rps must be > 0 and <= {MAX_RPS:g}")
            self.rps = float(rps)
        if timeout_seconds is not None:
            if not (0 < timeout_seconds <= MAX_TIMEOUT):
                raise ValueError(f"timeoutSeconds must be > 0 and <= {MAX_TIMEOUT:g}")
            self.timeout_seconds = float(timeout_seconds)

    def reset(self) -> None:
        for s in self.stats.values():
            s.reset()

    # --- traffic -------------------------------------------------------
    async def _loop(self, name: str, url: str) -> None:
        inflight = 0
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        while True:
            now = loop.time()
            if now < next_at:
                await asyncio.sleep(next_at - now)
            interval = 1.0 / self.rps
            next_at = max(next_at + interval, loop.time() - 1.0)  # drop backlog beyond 1 s

            if inflight >= MAX_INFLIGHT_PER_TARGET:
                self.stats[name].record(self.clock(), ok=False, status="error")
                continue
            inflight += 1
            task = asyncio.create_task(self._one(name, url))
            self._inflight.add(task)

            def _done(t: asyncio.Task) -> None:
                nonlocal inflight
                inflight -= 1
                self._inflight.discard(t)

            task.add_done_callback(_done)

    async def _one(self, name: str, url: str) -> None:
        stats = self.stats[name]
        started = time.perf_counter()
        try:
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            async with self._session.get(url, timeout=timeout) as resp:
                raw = await resp.read()
                latency = (time.perf_counter() - started) * 1000.0
                code = str(resp.status)
                if 200 <= resp.status < 300:
                    pod = node = None
                    try:
                        data = json.loads(raw)
                        pod, node = data.get("pod"), data.get("node")
                    except (ValueError, AttributeError):
                        pass
                    stats.record(self.clock(), ok=True, status=code, latency_ms=latency, pod=pod, node=node)
                else:
                    stats.record(self.clock(), ok=False, status=code)
        except asyncio.TimeoutError:
            stats.record(self.clock(), ok=False, status="timeout")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection refused/reset, DNS failure, ...
            log.debug("request to %s failed: %r", url, exc)
            stats.record(self.clock(), ok=False, status="error")

    # --- reporting -----------------------------------------------------
    def report(self, window: int = 300) -> dict:
        now = self.clock()
        return {
            "running": self.running,
            "rps": self.rps,
            "timeoutSeconds": self.timeout_seconds,
            "startedAt": iso(self.started_at) if self.started_at else None,
            "generatedAt": iso(now),
            "windowSeconds": window,
            "targets": {n: s.snapshot(now, window) for n, s in self.stats.items()},
        }


# --- HTTP API ------------------------------------------------------------
def make_app(gen: LoadGenerator) -> web.Application:
    def state() -> dict:
        return {"running": gen.running, "rps": gen.rps, "timeoutSeconds": gen.timeout_seconds}

    async def healthz(_req: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def stats(req: web.Request) -> web.Response:
        try:
            window = int(req.query.get("window", "300"))
            if not (1 <= window <= SERIES_SECONDS):
                raise ValueError
        except ValueError:
            return web.json_response({"detail": f"window must be an integer 1..{SERIES_SECONDS}"}, status=400)
        return web.json_response(gen.report(window))

    async def start(_req: web.Request) -> web.Response:
        await gen.start()
        return web.json_response(state())

    async def stop(_req: web.Request) -> web.Response:
        await gen.stop()
        return web.json_response(state())

    async def reset(_req: web.Request) -> web.Response:
        gen.reset()
        return web.json_response(state())

    async def config(req: web.Request) -> web.Response:
        try:
            body = await req.json()
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            rps = body.get("rps")
            timeout = body.get("timeoutSeconds")
            for key, val in (("rps", rps), ("timeoutSeconds", timeout)):
                if val is not None and (isinstance(val, bool) or not isinstance(val, (int, float))):
                    raise ValueError(f"{key} must be a number")
            gen.configure(rps, timeout)
        except ValueError as exc:  # includes JSON decode errors
            return web.json_response({"detail": str(exc)}, status=400)
        return web.json_response(state())

    app = web.Application()
    app.add_routes([
        web.get("/healthz", healthz),
        web.get("/stats", stats),
        web.post("/control/start", start),
        web.post("/control/stop", stop),
        web.post("/control/reset", reset),
        web.post("/control/config", config),
    ])

    async def on_cleanup(_app: web.Application) -> None:
        await gen.stop()

    app.on_cleanup.append(on_cleanup)
    return app


def parse_targets(spec: str) -> dict[str, str]:
    targets = {}
    for part in filter(None, (p.strip() for p in spec.split(","))):
        name, sep, url = part.partition("=")
        if not sep or not name or not url:
            raise ValueError(f"invalid target '{part}', expected name=url")
        targets[name.strip()] = url.strip()
    if not targets:
        raise ValueError("no targets configured")
    return targets


async def console_reporter(gen: LoadGenerator, every: float) -> None:
    while True:
        await asyncio.sleep(every)
        rep = gen.report(int(every))
        parts = []
        for name, t in rep["targets"].items():
            avail = "n/a" if t["availabilityPct"] is None else f"{t['availabilityPct']:.1f}%"
            parts.append(f"{name}: total={t['total']} ok={t['success']} fail={t['failed']} "
                         f"avail={avail} p95={t['p95LatencyMs']}ms")
        print(f"[{rep['generatedAt']}] last {int(every)}s | " + " | ".join(parts), flush=True)


async def window_logger(gen: LoadGenerator, every: float) -> None:
    """Emit one raw JSON line per target every `every` seconds so Container Insights (ContainerLogV2) can feed
    the availability/latency KQL and alerts. Counts come from the same real counters as /stats."""
    while True:
        await asyncio.sleep(every)
        if not gen.running:
            continue
        rep = gen.report(int(every))
        for name, t in rep["targets"].items():
            print(json.dumps({"msg": "loadgen_window", "target": name, "windowSeconds": int(every), "total": t["total"],
                              "success": t["success"], "failed": t["failed"], "avgLatencyMs": t["avgLatencyMs"],
                              "p95LatencyMs": t["p95LatencyMs"]}), flush=True)


async def run(args: argparse.Namespace) -> None:
    gen = LoadGenerator(parse_targets(args.targets), args.rps, args.timeout)
    runner = web.AppRunner(make_app(gen), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    log.info("loadgen API on http://%s:%s (targets=%s)", args.host, args.port, gen.targets)
    if args.autostart:
        await gen.start()
    reporter = asyncio.create_task(console_reporter(gen, args.report_every)) if args.report_every > 0 else None
    window_log = asyncio.create_task(window_logger(gen, args.window_log_seconds)) if args.window_log_seconds > 0 else None
    try:
        if args.duration:
            await asyncio.sleep(args.duration)
        else:
            await asyncio.Event().wait()
    finally:
        for t in (reporter, window_log):
            if t:
                t.cancel()
        await runner.cleanup()


def build_parser() -> argparse.ArgumentParser:
    env = os.environ.get
    p = argparse.ArgumentParser(description="AKS auto-repair demo load generator")
    p.add_argument("--targets", default=env("TARGETS", DEFAULT_TARGETS),
                   help="comma separated name=url list (env TARGETS)")
    p.add_argument("--rps", type=float, default=float(env("RPS", "5")), help="requests/second per target (env RPS)")
    p.add_argument("--timeout", type=float, default=float(env("TIMEOUT_SECONDS", "2")),
                   help="request timeout seconds (env TIMEOUT_SECONDS)")
    p.add_argument("--host", default=env("HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(env("PORT", "8080")), help="control/stats port (env PORT)")
    p.add_argument("--no-autostart", dest="autostart", action="store_false",
                   default=env("AUTOSTART", "true").lower() != "false")
    p.add_argument("--duration", type=float, default=0, help="exit after N seconds (0 = run forever)")
    p.add_argument("--report-every", type=float, default=float(env("REPORT_EVERY", "0")),
                   help="print a console summary every N seconds (0 = off)")
    p.add_argument("--window-log-seconds", dest="window_log_seconds", type=float, default=float(env("WINDOW_LOG_SECONDS", "10")),
                   help="emit JSON 'loadgen_window' log lines every N seconds for Log Analytics (0 = off; env WINDOW_LOG_SECONDS)")
    return p


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
    args = build_parser().parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
