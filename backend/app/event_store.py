"""Append-only JSONL event store, one file per UTC day, de-duplicated by event id (uid + count)."""
from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .models import Event

log = logging.getLogger("app.event_store")


class EventStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._lock = threading.Lock()
        self._seen: set[str] | None = None

    def _path_for(self, day: datetime) -> Path:
        return self.directory / f"{day.astimezone(UTC):%Y-%m-%d}.jsonl"

    def _load_seen(self) -> set[str]:
        if self._seen is None:
            self._seen = {e.id for e in self.read(days=3650)}
        return self._seen

    def append_many(self, events: list[Event]) -> int:
        """Persists events that were not stored before; returns the number written."""
        written = 0
        with self._lock:
            seen = self._load_seen()
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                for event in events:
                    if event.id in seen:
                        continue
                    day = _event_day(event)
                    with self._path_for(day).open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(event.model_dump(), separators=(",", ":")) + "\n")
                    seen.add(event.id)
                    written += 1
            except OSError:
                log.exception("event store write failed", extra={"directory": str(self.directory)})
        return written

    def read(self, days: int = 7) -> list[Event]:
        if not self.directory.exists():
            return []
        cutoff = datetime.now(UTC) - timedelta(days=days)
        events: dict[str, Event] = {}
        for path in sorted(self.directory.glob("*.jsonl")):
            try:
                day = datetime.strptime(path.stem, "%Y-%m-%d").replace(tzinfo=UTC)
            except ValueError:
                continue
            if day < cutoff - timedelta(days=1):
                continue
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = Event.model_validate_json(line)
                    except ValueError:
                        log.warning("skipping malformed event line", extra={"file": path.name})
                        continue
                    events[event.id] = event
        return list(events.values())


def _event_day(event: Event) -> datetime:
    try:
        return datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(UTC)
