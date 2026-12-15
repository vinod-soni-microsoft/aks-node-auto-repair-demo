"""Read endpoints of the dashboard-api."""
from __future__ import annotations

import csv
import io
import json
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from ..api import get_ctx, guard, resolve_provider
from ..lifecycle import build_lifecycle
from ..models import Event, Mode
from ..providers import AppContext, overview_for
from ..timeline import build_timeline
from .proxy import runner_status

router = APIRouter()


@router.get("/health")
def health(ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    return {"status": "ok", "version": ctx.settings.version}


@router.get("/config")
def config(ctx: AppContext = Depends(get_ctx)) -> dict:
    s = ctx.settings
    live_ok, live_reason = ctx.live_status()
    experiments = runner_status(ctx)
    return {
        "liveAvailable": live_ok,
        "liveReason": live_reason,
        "experimentsEnabled": experiments,
        "readOnly": not experiments,
        "cluster": {
            "subscriptionName": s.subscription_name, "resourceGroup": s.resource_group,
            "clusterName": s.cluster_name, "region": s.region,
        },
        "version": s.version,
    }


@router.get("/overview")
def overview(mode: Mode = "simulation", window: int = Query(300, ge=10, le=3600), ctx: AppContext = Depends(get_ctx)) -> dict:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        return overview_for(provider, ctx.settings, window).model_dump()


@router.get("/nodes")
def nodes(mode: Mode = "simulation", ctx: AppContext = Depends(get_ctx)) -> list[dict]:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        return [n.model_dump() for n in provider.nodes()]


@router.get("/pods")
def pods(mode: Mode = "simulation", namespace: str | None = None, ctx: AppContext = Depends(get_ctx)) -> list[dict]:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        return [p.model_dump() for p in provider.pods(namespace)]


def filter_events(
    events: list[Event], reason: str | None, node: str | None, q: str | None, severity: str | None
) -> list[Event]:
    needle = q.lower() if q else None
    out = []
    for e in events:
        if reason and e.reason.lower() != reason.lower():
            continue
        if node and e.node != node:
            continue
        if severity and e.severity != severity:
            continue
        if needle and needle not in f"{e.reason} {e.message} {e.object} {e.node or ''} {e.component}".lower():
            continue
        out.append(e)
    return out


@router.get("/events")
def events(
    mode: Mode = "simulation", limit: int = Query(200, ge=1, le=5000), reason: str | None = None,
    node: str | None = None, q: str | None = None, severity: Literal["info", "warning", "error"] | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> list[dict]:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        selected = filter_events(provider.events(), reason, node, q, severity)
    return [e.model_dump() for e in selected[:limit]]


_CSV_COLUMNS = ["id", "timestamp", "node", "object", "namespace", "reason", "message", "type", "severity", "component",
                "category", "isAksAutoRepair", "source"]


def _csv_safe(value: object) -> object:
    # Prevent spreadsheet formula injection from event text.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


@router.get("/events/export")
def export_events(mode: Mode = "simulation", format: Literal["json", "csv"] = "json",
                  ctx: AppContext = Depends(get_ctx)) -> Response:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        items = [e.model_dump() for e in provider.events()]
    name = f"events-{mode}"
    if format == "json":
        return Response(json.dumps(items, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for item in items:
        writer.writerow({k: _csv_safe(item.get(k)) for k in _CSV_COLUMNS})
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@router.get("/metrics")
def metrics(mode: Mode = "simulation", window: int = Query(300, ge=10, le=3600), ctx: AppContext = Depends(get_ctx)) -> dict:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        stats = provider.metrics(window)
    return {**stats, "mode": mode, "source": mode}


@router.get("/timeline")
def timeline(mode: Mode = "simulation", window: int = Query(1800, ge=10, le=86400), ctx: AppContext = Depends(get_ctx)) -> list[dict]:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        events_ = provider.events()
        markers = build_timeline(events_, provider.nodes(events_), provider.metrics(min(window, 3600)), window,
                                 provider.mode, provider.now())
    return [m.model_dump() for m in markers]


@router.get("/lifecycle")
def lifecycle(mode: Mode = "simulation", ctx: AppContext = Depends(get_ctx)) -> dict:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        events_ = provider.events()
        return build_lifecycle(events_, provider.nodes(events_), provider.mode, provider.simulated).model_dump()
