"""Server-Sent Events stream."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from ..api import ApiError, get_ctx, guard, resolve_provider
from ..models import Mode
from ..providers import AppContext, snapshot_for

log = logging.getLogger("app.stream")
router = APIRouter()
HEARTBEAT_SECONDS = 15


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _build(ctx: AppContext, mode: str) -> dict:
    provider = resolve_provider(ctx, mode)
    with guard(provider):
        return snapshot_for(provider, ctx.settings)


@router.get("/stream")
async def stream(
    request: Request, mode: Mode = "simulation", count: int | None = Query(None, ge=1, le=1000, description="Stop after N snapshots (testing)"),
    ctx: AppContext = Depends(get_ctx),
) -> StreamingResponse:
    # Validate the mode up front so failures are a normal HTTP error, not a broken stream.
    await run_in_threadpool(resolve_provider, ctx, mode)
    interval = ctx.settings.stream_interval

    async def events() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        sent = 0
        last_beat = time.monotonic()
        while not await request.is_disconnected():
            try:
                snapshot = await run_in_threadpool(_build, ctx, mode)
                yield _sse("snapshot", snapshot)
            except ApiError as exc:
                yield _sse("error", exc.body)
            except Exception:
                log.exception("snapshot failed")
                yield _sse("error", {"detail": "snapshot_failed"})
            sent += 1
            if count is not None and sent >= count:
                return
            await asyncio.sleep(interval)
            if time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                last_beat = time.monotonic()
                yield ": heartbeat\n\n"

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
