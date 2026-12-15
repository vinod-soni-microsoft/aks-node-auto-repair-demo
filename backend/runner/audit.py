"""Audit log: in-memory ring plus append-only JSONL file for every runner action."""
from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("runner.audit")


class AuditLog:
    def __init__(self, directory: Path | None, maxlen: int = 2000):
        self.directory = Path(directory) if directory else None
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, action: str, **fields: Any) -> dict[str, Any]:
        now = datetime.now(UTC)
        entry = {"ts": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"), "action": action, **fields}
        with self._lock:
            self._entries.append(entry)
            if self.directory:
                try:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    with (self.directory / f"runner-audit-{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(entry, default=str) + "\n")
                except OSError:
                    log.exception("audit file write failed")
        log.info("audit", extra={"auditAction": action, "auditFields": fields})
        return entry

    def entries(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._entries)[-limit:]
