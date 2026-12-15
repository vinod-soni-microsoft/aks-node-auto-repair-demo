"""Shared API helpers: error type, context access and provider resolution."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import Request

from .kube_live import LiveUnavailable
from .providers import AppContext, LiveProvider, ReplayProvider, SimulationProvider

log = logging.getLogger("app.api")


class ApiError(Exception):
    """Raised to produce a top-level JSON body such as {"detail": "live_unavailable", "reason": "..."}."""

    def __init__(self, status_code: int, detail: str, **extra: Any):
        super().__init__(detail)
        self.status_code = status_code
        self.body = {"detail": detail, **extra}


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


@contextmanager
def guard(provider: Any) -> Iterator[None]:
    """Turns unexpected Kubernetes errors of the live provider into 503 live_unavailable (no silent fallback)."""
    try:
        yield
    except ApiError:
        raise
    except Exception as exc:
        if getattr(provider, "mode", None) != "live":
            raise
        log.warning("live call failed", extra={"error": str(exc)[:300]})
        raise ApiError(503, "live_unavailable", reason=f"Kubernetes API error: {str(exc)[:200]}") from exc


def resolve_provider(ctx: AppContext, mode: str) -> Any:
    if mode == "simulation":
        return SimulationProvider(ctx.simulation)
    if mode == "replay":
        if not ctx.replay.active:
            raise ApiError(409, "replay_not_active", reason="start a replay with POST /api/replay/start first")
        return ReplayProvider(ctx.replay.recording, ctx.replay.cursor())  # type: ignore[arg-type]
    try:
        return LiveProvider(ctx, ctx.live_collector())
    except LiveUnavailable as exc:
        raise ApiError(503, "live_unavailable", reason=exc.reason) from exc
