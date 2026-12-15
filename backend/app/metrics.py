"""Load generator statistics: fetching, normalisation, availability and overview computation."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from .config import Settings
from .events import iso
from .models import AvailabilityPair, HttpSummary, Node, Overview, Pod, ReplicaPair, Replicas

log = logging.getLogger("app.metrics")


class LoadgenUnavailable(Exception):
    pass


def empty_target() -> dict[str, Any]:
    return {
        "total": 0, "success": 0, "failed": 0, "availabilityPct": None, "avgLatencyMs": None, "p95LatencyMs": None,
        "statusCodes": {"200": 0, "503": 0, "timeout": 0, "error": 0}, "podsSeen": {}, "series": [],
    }


def empty_stats(window: int, source: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "running": False, "rps": None, "timeoutSeconds": None, "startedAt": None,
        "generatedAt": iso(datetime.now(UTC)), "windowSeconds": window,
        "targets": {"a": empty_target(), "b": empty_target()},
        "replicas": [], "source": source, "unavailableReason": reason,
    }


def availability_pct(target: dict[str, Any]) -> float | None:
    """success / total * 100 from raw counters; None (never 100) when nothing was requested."""
    total = target.get("total") or 0
    if total <= 0:
        return None
    return round((target.get("success") or 0) / total * 100, 3)


def normalize_stats(raw: dict[str, Any], window: int, source: str) -> dict[str, Any]:
    """Re-derives availability from the counters instead of trusting the reported value."""
    stats = dict(raw)
    targets = {}
    for key in ("a", "b"):
        target = {**empty_target(), **(raw.get("targets", {}).get(key) or {})}
        target["availabilityPct"] = availability_pct(target)
        targets[key] = target
    stats["targets"] = targets
    stats.setdefault("replicas", [])
    stats.setdefault("windowSeconds", window)
    stats["source"] = source
    return stats


def fetch_loadgen_stats(url: str, window: int, timeout: float = 3.0) -> dict[str, Any]:
    if not url:
        raise LoadgenUnavailable("LOADGEN_URL is not configured")
    try:
        response = httpx.get(f"{url}/stats", params={"window": window}, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LoadgenUnavailable(f"loadgen unreachable: {str(exc)[:150]}") from exc


def http_summary(stats: dict[str, Any], window: int) -> HttpSummary:
    targets = [stats["targets"][k] for k in ("a", "b")]
    total = sum(t.get("total") or 0 for t in targets)
    if total <= 0:
        return HttpSummary(windowSeconds=window)
    success = sum(t.get("success") or 0 for t in targets)
    weighted = [(t["avgLatencyMs"], t["total"]) for t in targets if t.get("avgLatencyMs") is not None and t["total"]]
    p95s = [t["p95LatencyMs"] for t in targets if t.get("p95LatencyMs") is not None]
    return HttpSummary(
        successRatePct=round(success / total * 100, 3),
        failureRatePct=round((total - success) / total * 100, 3),
        avgLatencyMs=round(sum(v * w for v, w in weighted) / sum(w for _, w in weighted), 1) if weighted else None,
        p95LatencyMs=max(p95s) if p95s else None,  # worst target; percentiles cannot be averaged
        windowSeconds=window,
    )


def build_overview(
    settings: Settings,
    nodes: list[Node],
    pods: list[Pod],
    replicas: dict[str, dict[str, int]],
    stats: dict[str, Any],
    kubernetes_version: str | None,
    mode: str,
    window: int,
    simulated_label: str | None = None,
    subscription_name: str | None = None,
) -> Overview:
    ready = sum(1 for n in nodes if n.status in ("Ready", "Recovered"))
    repairing = sum(1 for n in nodes if n.status == "Repairing")
    not_ready = sum(1 for n in nodes if n.status in ("NotReady", "Unknown"))
    return Overview(
        subscriptionName=settings.subscription_name if subscription_name is None else subscription_name,
        resourceGroup=settings.resource_group,
        clusterName=settings.cluster_name,
        region=settings.region,
        kubernetesVersion=kubernetes_version,
        totalNodes=len(nodes),
        readyNodes=ready,
        notReadyNodes=not_ready,
        repairingNodes=repairing,
        activeRepair=any(n.activeRepair is not None for n in nodes),
        totalPods=len(pods),
        replicas=ReplicaPair(
            a=Replicas(**replicas.get("a", {})), b=Replicas(**replicas.get("b", {}))
        ),
        availability=AvailabilityPair(a=availability_pct(stats["targets"]["a"]), b=availability_pct(stats["targets"]["b"])),
        http=http_summary(stats, window),
        refreshedAt=iso(datetime.now(UTC)),
        mode=mode,  # type: ignore[arg-type]
        source=mode,  # type: ignore[arg-type]
        simulatedLabel=simulated_label,
    )
