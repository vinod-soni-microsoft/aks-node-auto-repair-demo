"""dashboard-api: read-only FastAPI application (port 8000)."""
from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import ApiError
from .config import Settings, get_settings
from .logging_config import configure_logging
from .providers import AppContext
from .routers import content, proxy, read, stream

log = logging.getLogger("app.main")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="AKS Node Auto-Repair Demo - dashboard-api", version=settings.version)
    app.state.ctx = AppContext(settings)

    app.add_middleware(
        CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"], allow_headers=["Content-Type"],
    )

    @app.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(exc.body, status_code=exc.status_code)

    @app.middleware("http")
    async def access_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        response = await call_next(request)
        log.info("request", extra={
            "method": request.method, "path": request.url.path, "status": response.status_code,
            "durationMs": round((time.perf_counter() - started) * 1000, 1),
        })
        return response

    for module in (read, stream, content, proxy):
        app.include_router(module.router, prefix="/api")
    log.info("dashboard-api started", extra={"version": settings.version, "liveEnabled": settings.live_enabled})
    return app


app = create_app()
