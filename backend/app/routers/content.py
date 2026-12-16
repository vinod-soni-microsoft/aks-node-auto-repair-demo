"""Simulation, recordings, replay and report endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..api import ApiError, get_ctx, guard, resolve_provider
from ..capture import capture
from ..models import RecordingCreate, ReplayStart, ReportRequest, ScenarioRequest
from ..providers import AppContext, ReplayProvider
from ..recordings import RecordingNotFound, time_range
from ..report import build_report_data, render

router = APIRouter()


@router.get("/simulation/state")
def simulation_state(ctx: AppContext = Depends(get_ctx)) -> dict:
    return ctx.simulation.state()


@router.post("/simulation/scenario")
def simulation_scenario(body: ScenarioRequest, ctx: AppContext = Depends(get_ctx)) -> dict:
    ctx.simulation.set_scenario(body.scenario)
    return ctx.simulation.state()


@router.post("/simulation/reset")
def simulation_reset(ctx: AppContext = Depends(get_ctx)) -> dict:
    ctx.simulation.reset()
    return ctx.simulation.state()


@router.get("/recordings")
def list_recordings(ctx: AppContext = Depends(get_ctx)) -> list[dict]:
    return ctx.recordings.list()


@router.get("/recordings/{recording_id}")
def get_recording(recording_id: str, ctx: AppContext = Depends(get_ctx)) -> dict:
    try:
        return ctx.recordings.get(recording_id)
    except RecordingNotFound as exc:
        raise ApiError(404, "recording_not_found") from exc


@router.post("/recordings", status_code=201)
def create_recording(body: RecordingCreate, ctx: AppContext = Depends(get_ctx)) -> dict:
    if body.mode == "replay":
        raise ApiError(400, "cannot_record_replay", reason="record from live or simulation mode")
    provider = resolve_provider(ctx, body.mode)
    with guard(provider):
        recording = capture(provider, ctx.settings, body.name, body.description)
    return ctx.recordings.save(recording)


@router.post("/replay/start")
def replay_start(body: ReplayStart, ctx: AppContext = Depends(get_ctx)) -> dict:
    try:
        recording = ctx.recordings.get(body.recordingId)
    except RecordingNotFound as exc:
        raise ApiError(404, "recording_not_found") from exc
    return ctx.replay.start(recording, body.speed)


@router.post("/replay/stop")
def replay_stop(ctx: AppContext = Depends(get_ctx)) -> dict:
    return ctx.replay.stop()


@router.get("/replay/state")
def replay_state(ctx: AppContext = Depends(get_ctx)) -> dict:
    return ctx.replay.state()


@router.post("/report")
def report(body: ReportRequest, ctx: AppContext = Depends(get_ctx)) -> Response:
    recording = None
    if body.recordingId:
        try:
            recording = ctx.recordings.get(body.recordingId)
        except RecordingNotFound as exc:
            raise ApiError(404, "recording_not_found") from exc
        provider = ReplayProvider(recording, time_range(recording)[1])
    else:
        provider = resolve_provider(ctx, body.mode)
    with guard(provider):
        data = build_report_data(provider, ctx.settings, body.customer, window=3600 if recording else 300, recording=recording)
    content, media_type, filename = render(data, body.format)
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
