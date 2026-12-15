"""Recording storage (JSON files) and the replay engine."""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .events import iso, parse_ts
from .models import Event, Node, Pod

log = logging.getLogger("app.recordings")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,80}$")


class RecordingNotFound(Exception):
    pass


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
    return slug or "recording"


class RecordingStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def _path(self, recording_id: str) -> Path:
        if not ID_RE.match(recording_id):
            raise RecordingNotFound(recording_id)
        return self.directory / f"{recording_id}.json"

    def list(self) -> list[dict[str, Any]]:
        if not self.directory.exists():
            return []
        out = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                log.warning("unreadable recording", extra={"file": path.name})
                continue
            out.append(summary(data))
        return sorted(out, key=lambda r: r.get("capturedAt") or "", reverse=True)

    def get(self, recording_id: str) -> dict[str, Any]:
        path = self._path(recording_id)
        if not path.exists():
            raise RecordingNotFound(recording_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, recording: dict[str, Any]) -> dict[str, Any]:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(recording["id"]).write_text(json.dumps(recording, indent=1), encoding="utf-8")
        return summary(recording)


def summary(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": data["id"], "name": data.get("name"), "description": data.get("description", ""),
        "capturedFrom": data.get("capturedFrom"), "capturedAt": data.get("capturedAt"),
        "startTime": data.get("startTime"), "endTime": data.get("endTime"),
        "eventCount": len(data.get("events", [])), "label": data.get("label"),
    }


def time_range(recording: dict[str, Any]) -> tuple[datetime, datetime]:
    stamps: list[datetime] = []
    for ev in recording.get("events", []):
        if (t := parse_ts(ev.get("timestamp"))) is not None:
            stamps.append(t)
    for target in recording.get("metrics", {}).get("targets", {}).values():
        series = target.get("series") or []
        for bucket in (series[:1] + series[-1:]):
            if (t := parse_ts(bucket.get("t"))) is not None:
                stamps.append(t)
    for entry in recording.get("nodeHistory", []):
        if (t := parse_ts(entry.get("t"))) is not None:
            stamps.append(t)
    if not stamps:
        now = datetime.now(UTC)
        return now, now
    return min(stamps), max(stamps)


def build_recording(
    *, recording_id: str, name: str, description: str, captured_from: str, label: str, events: list[Event],
    nodes: list[Node], pods: list[Pod], stats: dict[str, Any], timeline: list[Any], lifecycle: dict[str, Any],
    node_history: list[dict[str, Any]], cluster: dict[str, Any], captured_at: datetime | None = None,
) -> dict[str, Any]:
    recording: dict[str, Any] = {
        "id": recording_id, "name": name, "description": description, "capturedFrom": captured_from,
        "capturedAt": iso(captured_at or datetime.now(UTC)), "label": label, "cluster": cluster,
        "events": [e.model_dump() for e in events], "nodes": [n.model_dump() for n in nodes],
        "pods": [p.model_dump() for p in pods], "metrics": stats,
        "timeline": [m.model_dump() if hasattr(m, "model_dump") else m for m in timeline],
        "lifecycle": lifecycle, "nodeHistory": node_history,
    }
    start, end = time_range(recording)
    recording["startTime"], recording["endTime"] = iso(start), iso(end)
    return recording


class ReplayEngine:
    """Replays a recording; the cursor advances with wall-clock time multiplied by `speed`."""

    def __init__(self, clock: Callable[[], datetime] | None = None):
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self.recording: dict[str, Any] | None = None
        self.speed = 1.0
        self._started: datetime | None = None
        self._range: tuple[datetime, datetime] | None = None

    @property
    def active(self) -> bool:
        return self.recording is not None

    def start(self, recording: dict[str, Any], speed: float) -> dict[str, Any]:
        with self._lock:
            self.recording = recording
            self.speed = speed
            self._started = self._clock()
            self._range = time_range(recording)
        return self.state()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self.recording = None
            self._started = None
            self._range = None
        return self.state()

    def cursor(self, now: datetime | None = None) -> datetime:
        assert self._range and self._started
        elapsed = ((now or self._clock()) - self._started).total_seconds() * self.speed
        return min(self._range[1], self._range[0] + timedelta(seconds=elapsed))

    def state(self, now: datetime | None = None) -> dict[str, Any]:
        if not self.recording or not self._range:
            return {"active": False, "source": "replay"}
        start, end = self._range
        cursor = self.cursor(now)
        return {
            "active": True, "source": "replay", "recordingId": self.recording["id"],
            "name": self.recording.get("name"), "capturedFrom": self.recording.get("capturedFrom"),
            "label": self.recording.get("label"), "speed": self.speed,
            "startTime": iso(start), "endTime": iso(end), "cursor": iso(cursor),
            "positionSeconds": round((cursor - start).total_seconds(), 1),
            "durationSeconds": round((end - start).total_seconds(), 1), "finished": cursor >= end,
        }
