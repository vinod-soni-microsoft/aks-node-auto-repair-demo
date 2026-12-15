"""Proxy to the privileged experiment-runner. The dashboard-api itself never writes to Kubernetes."""
from __future__ import annotations

import logging
import time

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ..api import get_ctx
from ..providers import AppContext

log = logging.getLogger("app.proxy")
router = APIRouter()
_STATUS_TTL = 10.0
_status_cache: dict[str, tuple[float, bool]] = {}


def _disabled(reason: str | None = None) -> JSONResponse:
    body = {"detail": "experiments_disabled"}
    if reason:
        body["reason"] = reason
    return JSONResponse(body, status_code=503)


def runner_status(ctx: AppContext) -> bool:
    """True when the runner is reachable and reports experiments enabled (cached briefly)."""
    url = ctx.settings.runner_url
    if not url:
        return False
    hit = _status_cache.get(url)
    if hit and time.monotonic() - hit[0] < _STATUS_TTL:
        return hit[1]
    try:
        response = httpx.get(f"{url}/healthz", timeout=1.5)
        enabled = response.status_code == 200 and bool(response.json().get("experimentsEnabled"))
    except (httpx.HTTPError, ValueError):
        enabled = False
    _status_cache[url] = (time.monotonic(), enabled)
    return enabled


async def _forward(request: Request, ctx: AppContext) -> Response:
    s = ctx.settings
    if not s.runner_url or not s.runner_token:
        return _disabled("runner not configured")
    headers = {"X-Runner-Token": s.runner_token}
    if content_type := request.headers.get("content-type"):
        headers["Content-Type"] = content_type
    params = [(k, v) for k, v in request.query_params.multi_items() if k != "mode"]
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            upstream = await client.request(
                request.method, f"{s.runner_url}{request.url.path}", params=params, headers=headers,
                content=await request.body(),
            )
    except httpx.HTTPError as exc:
        log.warning("runner unreachable", extra={"error": str(exc)[:200]})
        return _disabled("runner unreachable")
    return Response(
        upstream.content, status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


def _register(prefix: str) -> None:
    @router.api_route(f"/{prefix}/{{path:path}}", methods=["GET", "POST", "DELETE"], name=f"proxy_{prefix}")
    async def proxy(request: Request, path: str, ctx: AppContext = Depends(get_ctx)) -> Response:
        return await _forward(request, ctx)


for _prefix in ("experiments", "workloads", "traffic"):
    _register(_prefix)
