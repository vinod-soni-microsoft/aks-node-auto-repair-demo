#!/usr/bin/env python3
"""Trim a recording to a time window so a replay starts shortly before the incident.

Only filters existing data (events, request-counter series, timeline); nothing is generated. The trimmed copy
keeps `capturedFrom` and states the trimming in its name/description.

Usage: python scripts/trim-recording.py <recording.json> <startUtc> <endUtc> [outputId]
Example: python scripts/trim-recording.py reports/recordings/<id>.json 2026-12-16T03:50:00Z 2026-12-16T04:07:00Z
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    src, start_s, end_s = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    start, end = ts(start_s), ts(end_s)
    rec = json.loads(src.read_text(encoding="utf-8"))
    inside = lambda value: value and start <= ts(value) <= end  # noqa: E731

    rec["events"] = [e for e in rec.get("events", []) if inside(e.get("timestamp"))]
    rec["timeline"] = [m for m in rec.get("timeline", []) if inside(m.get("timestamp"))]
    metrics = rec.get("metrics") or {}
    for target in (metrics.get("targets") or {}).values():
        target["series"] = [s for s in target.get("series", []) if inside(s.get("t"))]
    if isinstance(metrics.get("replicas"), list):
        metrics["replicas"] = [r for r in metrics["replicas"] if inside(r.get("t"))]
    rec["startTime"], rec["endTime"] = start_s, end_s
    base_id = rec["id"]
    rec["id"] = sys.argv[4] if len(sys.argv) > 4 else f"{base_id}-trimmed"
    rec["name"] = f"{rec['name']} (trimmed {start_s} to {end_s})"
    rec["description"] = f"{rec.get('description', '')} Trimmed from recording '{base_id}' to the window above; data not otherwise modified.".strip()
    out = src.with_name(f"{rec['id']}.json")
    out.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(f"wrote {out} events={len(rec['events'])} series={len(next(iter(metrics['targets'].values()))['series'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
