"""experiment-runner: privileged FastAPI application (port 8001)."""
from __future__ import annotations

import hmac
import logging
import threading
import time
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.logging_config import configure_logging

from . import workloads
from .audit import AuditLog
from .config import RunnerSettings, get_runner_settings
from .engine import ExperimentError, ExperimentManager
from .kube import KubeOps

log = logging.getLogger("runner.main")


class RunnerError(Exception):
    def __init__(self, status: int, body: dict[str, Any]):
        super().__init__(body.get("detail"))
        self.status = status
        self.body = body


class PreflightRequest(BaseModel):
    scenario: str
    targetNode: str | list[str]
    targetScenario: str = "a"


class StartRequest(PreflightRequest):
    preflightId: str
    confirmation: str


class RunnerContext:
    def __init__(self, settings: RunnerSettings, kube: KubeOps | None = None):
        self.settings = settings
        self.audit = AuditLog(settings.audit_dir)
        self._kube = kube
        self._manager: ExperimentManager | None = None
        self._lock = threading.Lock()

    def kube(self) -> KubeOps:
        with self._lock:
            if self._kube is None:
                try:
                    self._kube = KubeOps.from_environment()
                except Exception as exc:
                    raise RunnerError(503, {"detail": "kube_unavailable", "reason": str(exc)[:200]}) from exc
            return self._kube

    def manager(self) -> ExperimentManager:
        kube = self.kube()
        with self._lock:
            if self._manager is None:
                self._manager = ExperimentManager(kube, self.settings, self.audit)
            return self._manager


def create_runner_app(settings: RunnerSettings | None = None, kube: KubeOps | None = None) -> FastAPI:
    settings = settings or get_runner_settings()
    configure_logging("INFO", "runner")
    app = FastAPI(title="AKS Node Auto-Repair Demo - experiment-runner", version=settings.version)
    app.state.ctx = RunnerContext(settings, kube)

    @app.exception_handler(RunnerError)
    async def runner_error(_: Request, exc: RunnerError) -> JSONResponse:
        return JSONResponse(exc.body, status_code=exc.status)

    @app.exception_handler(ExperimentError)
    async def experiment_error(_: Request, exc: ExperimentError) -> JSONResponse:
        return JSONResponse(exc.body, status_code=exc.status)

    @app.exception_handler(workloads.WorkloadError)
    async def workload_error(_: Request, exc: workloads.WorkloadError) -> JSONResponse:
        return JSONResponse(exc.body, status_code=exc.status)

    def ctx_of(request: Request) -> RunnerContext:
        return request.app.state.ctx

    def authenticate(request: Request, ctx: RunnerContext) -> None:
        provided = request.headers.get("X-Runner-Token")
        if not ctx.settings.token:
            raise RunnerError(503, {"detail": "experiments_disabled", "reason": "RUNNER_TOKEN not configured"})
        if not provided:
            raise RunnerError(401, {"detail": "missing_runner_token"})
        if not hmac.compare_digest(provided.encode(), ctx.settings.token.encode()):
            ctx.audit.record("auth_failed", path=request.url.path)
            raise RunnerError(403, {"detail": "invalid_runner_token"})

    def require_active(request: Request, ctx: RunnerContext = Depends(ctx_of)) -> RunnerContext:
        if not ctx.settings.enabled:
            raise RunnerError(503, {"detail": "experiments_disabled"})
        authenticate(request, ctx)
        return ctx

    @app.middleware("http")
    async def access_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        response = await call_next(request)
        log.info("request", extra={"method": request.method, "path": request.url.path, "status": response.status_code,
                                   "durationMs": round((time.perf_counter() - started) * 1000, 1)})
        return response

    @app.get("/healthz")
    def healthz(ctx: RunnerContext = Depends(ctx_of)) -> dict[str, Any]:
        return {"status": "ok", "version": ctx.settings.version, "experimentsEnabled": ctx.settings.enabled}

    @app.post("/api/experiments/preflight")
    def preflight(body: PreflightRequest, ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return ctx.manager().preflight(body.scenario, body.targetNode, body.targetScenario)

    @app.post("/api/experiments/start")
    def start(body: StartRequest, ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return ctx.manager().start(body.scenario, body.targetNode, body.preflightId, body.confirmation, body.targetScenario)

    @app.post("/api/experiments/stop")
    def stop(request: Request, ctx: RunnerContext = Depends(ctx_of)) -> dict[str, Any]:
        # Always allowed once authenticated, even when experiments are disabled; idempotent.
        authenticate(request, ctx)
        if not ctx.settings.enabled:
            return {"state": "idle", "note": "experiments disabled; nothing to stop", "rollback": {"status": "not_needed", "steps": []}}
        return ctx.manager().stop()

    @app.get("/api/experiments/current")
    def current(ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return ctx.manager().current()

    @app.get("/api/experiments/audit")
    def audit(limit: int = 200, ctx: RunnerContext = Depends(require_active)) -> list[dict[str, Any]]:
        return ctx.audit.entries(min(max(limit, 1), 1000))

    @app.post("/api/workloads/{key}/deploy")
    def deploy_workload(key: str, ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return workloads.deploy(ctx.kube(), ctx.settings, ctx.audit, key)

    @app.delete("/api/workloads/{key}")
    def delete_workload(key: str, ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return workloads.delete(ctx.kube(), ctx.settings, ctx.audit, key)

    def traffic(action: str, ctx: RunnerContext) -> dict[str, Any]:
        if not ctx.settings.loadgen_url:
            raise RunnerError(503, {"detail": "loadgen_unavailable", "reason": "LOADGEN_URL not configured"})
        ctx.audit.record("traffic", trafficAction=action)
        try:
            response = httpx.post(f"{ctx.settings.loadgen_url}/control/{action}", timeout=5.0)
            response.raise_for_status()
            return response.json() if response.content else {"status": action}
        except (httpx.HTTPError, ValueError) as exc:
            raise RunnerError(502, {"detail": "loadgen_error", "reason": str(exc)[:200]}) from exc

    @app.post("/api/traffic/start")
    def traffic_start(ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return traffic("start", ctx)

    @app.post("/api/traffic/stop")
    def traffic_stop(ctx: RunnerContext = Depends(require_active)) -> dict[str, Any]:
        return traffic("stop", ctx)

    return app


app = create_runner_app()
