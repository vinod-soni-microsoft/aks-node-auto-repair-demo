"""Report generation (html / json / md). Every section is labelled live / replay / simulation."""
from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .events import iso, parse_ts
from .lifecycle import build_lifecycle
from .providers import overview_for
from .timeline import build_timeline, event_durations

REFERENCES = [
    ("Node auto-repair in AKS (Microsoft Learn)", "https://learn.microsoft.com/azure/aks/node-auto-repair"),
    ("AKS best practices: scheduler, resource quotas and pod disruption budgets (Microsoft Learn)",
     "https://learn.microsoft.com/azure/aks/operator-best-practices-scheduler"),
    ("Azure Chaos Studio fault library (Microsoft Learn)",
     "https://learn.microsoft.com/azure/chaos-studio/chaos-studio-fault-library"),
    ("Kubernetes: Specifying a Disruption Budget", "https://kubernetes.io/docs/tasks/run-application/configure-pdb/"),
    ("Kubernetes: Pod Topology Spread Constraints",
     "https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/"),
]
LIMITATIONS = [
    "AKS node auto-repair is best effort and not an SLA; timings in this report are observations, not guarantees.",
    "Availability is successful requests / total requests from the load generator counters in the selected window; "
    "it is n/a when no requests were made.",
    "Recovery durations are computed only from timestamps of events that were observed; missing events mean no value.",
    "Simulation data is educational and compressed in time; it is not evidence of real AKS behaviour.",
    "Pod deletion, cordon/drain and VM shutdown do not prove native auto-repair; only events from the "
    "'aks-auto-repair' component do.",
    "Repair actions can be skipped by AKS (for example nodes with the shutdown taint or never registered).",
]
GUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
MASK = "[masked]"


def _mask(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        value = GUID_RE.sub(MASK, value)
        for secret in secrets:
            if secret:
                value = value.replace(secret, MASK)
        return value
    if isinstance(value, list):
        return [_mask(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v, secrets) for k, v in value.items()}
    return value


def availability_phases(stats: dict[str, Any], durations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Splits the REAL per-second request counters into before / during / after the observed node outage.

    The boundaries are the NotReady and Ready event timestamps of the first observed NotReady->Ready period;
    returns None when no such period was observed (nothing is invented)."""
    period = next((d for d in durations if d["label"] == "NotReady to Ready"), None)
    start = parse_ts(period["start"]) if period else None
    end = parse_ts(period["end"]) if period else None
    if not (period and start and end):
        return None
    targets: dict[str, Any] = {}
    for key in ("a", "b"):
        buckets: dict[str, dict[str, int]] = {p: {"total": 0, "success": 0, "failed": 0} for p in ("before", "during", "after")}
        for s in (stats.get("targets", {}).get(key) or {}).get("series") or []:
            ts = parse_ts(s["t"])
            if ts is None:
                continue
            phase = "before" if ts < start else "during" if ts <= end else "after"
            for field in ("total", "success", "failed"):
                buckets[phase][field] += s[field]
        targets[key] = {
            phase: {**c, "availabilityPct": round(c["success"] / c["total"] * 100, 3) if c["total"] else None}
            for phase, c in buckets.items()
        }
    return {"node": period["node"], "outageStart": period["start"], "outageEnd": period["end"],
            "outageSeconds": period["seconds"], "targets": targets}


def build_report_data(provider: Any, settings: Settings, customer: bool, window: int = 300,
                      recording: dict[str, Any] | None = None) -> dict[str, Any]:
    events = provider.events()
    nodes = provider.nodes(events)
    stats = provider.metrics(window)
    overview = overview_for(provider, settings, window, stats, nodes, subscription_name=MASK if customer else None)
    lifecycle = build_lifecycle(events, nodes, provider.mode, provider.simulated)
    timeline = build_timeline(events, nodes, stats, 24 * 3600, provider.mode, provider.now())
    durations = event_durations(events, provider.simulated)
    phases = availability_phases(provider.metrics(3600), durations)
    label = provider.mode
    if provider.mode == "replay":
        label = f"replay (captured from {(recording or {}).get('capturedFrom', 'unknown')})"
    elif provider.mode == "simulation":
        label = "simulation (SIMULATED - not real AKS behaviour)"

    def section(sid: str, title: str, content: Any) -> dict[str, Any]:
        return {"id": sid, "title": title, "source": provider.mode, "sourceLabel": label, "content": content}

    repair_events = [e.model_dump() for e in events if e.category == "auto-repair"]
    availability = {
        key: {
            "total": stats["targets"][key]["total"], "success": stats["targets"][key]["success"],
            "failed": stats["targets"][key]["failed"],
            "availabilityPct": stats["targets"][key]["availabilityPct"],
            "p95LatencyMs": stats["targets"][key]["p95LatencyMs"],
        }
        for key in ("a", "b")
    }
    data = {
        "title": "AKS Node Auto-Repair Demo Report",
        "generatedAt": iso(datetime.now(UTC)),
        "mode": provider.mode,
        "sourceLabel": label,
        "banner": provider.label,
        "customerMode": customer,
        "recording": {k: recording.get(k) for k in ("id", "name", "capturedFrom", "capturedAt", "description")}
        if recording else None,
        "sections": [
            section("cluster", "Cluster", overview.model_dump()),
            section("nodes", "Nodes", [n.model_dump() for n in nodes]),
            section("lifecycle", "Auto-repair lifecycle (documented stages vs. observed events)", lifecycle.model_dump()),
            section("auto-repair-events", "Auto-repair events", {
                "count": len(repair_events),
                "aksAutoRepairCount": sum(1 for e in repair_events if e["isAksAutoRepair"]),
                "events": repair_events[:100],
            }),
            section("availability", f"Availability (window {window}s, from request counters)", availability),
            section("availability-phases", "Availability before / during / after the observed node outage (request counters)",
                    phases or {"note": "No NotReady-to-Ready period was observed, so no before/during/after split can be computed."}),
            section("recovery", "Recovery times (computed from event timestamps only)", {
                "durations": durations,
                "note": "" if durations else "No recovery durations can be computed from the observed events.",
            }),
            section("timeline", "Timeline", [m.model_dump() for m in timeline]),
        ],
        "references": [{"title": t, "url": u} for t, u in REFERENCES],
        "limitations": LIMITATIONS,
    }
    if customer:
        secrets = [settings.subscription_name]
        data = _mask(data, secrets)
    return data


def render_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2)


def _fmt(value: Any) -> str:
    return "n/a" if value is None else str(value)


def render_md(data: dict[str, Any]) -> str:
    lines = [f"# {data['title']}", "", f"- Generated: {data['generatedAt']}", f"- Source: **{data['sourceLabel']}**"]
    if data.get("banner"):
        lines.append(f"- Notice: {data['banner']}")
    if data.get("recording"):
        lines.append(f"- Recording: {data['recording']['name']} (captured from {data['recording']['capturedFrom']})")
    lines.append("")
    for sec in data["sections"]:
        lines += [f"## {sec['title']}", f"_Source: {sec['sourceLabel']}_", ""]
        content = sec["content"]
        sid = sec["id"]
        if sid == "cluster":
            for key in ("subscriptionName", "resourceGroup", "clusterName", "region", "kubernetesVersion",
                        "totalNodes", "readyNodes", "notReadyNodes", "repairingNodes", "totalPods"):
                lines.append(f"- {key}: {_fmt(content.get(key))}")
        elif sid == "nodes":
            lines += ["| Node | Zone | SKU | Status | Pods | Ready since |", "|---|---|---|---|---|---|"]
            lines += [f"| {n['name']} | {_fmt(n['zone'])} | {_fmt(n['vmSku'])} | {n['status']} | {n['podCount']} | "
                      f"{_fmt(n['readyTransitionTime'])} |" for n in content]
        elif sid == "lifecycle":
            lines.append(content["note"])
            lines.append("")
            lines += [f"- **{s['label']}**: {s['status']}" + (f" - {s['evidence']}" if s.get("evidence") else "")
                      for s in content["stages"]]
        elif sid == "auto-repair-events":
            lines.append(f"{content['count']} repair-related events, {content['aksAutoRepairCount']} from aks-auto-repair.")
            lines += [f"- {e['timestamp']} {e['reason']} ({e['component']}) {e['node'] or ''}: {e['message']}"
                      for e in content["events"]]
        elif sid == "availability":
            lines += ["| Scenario | Total | Success | Failed | Availability % | p95 ms |", "|---|---|---|---|---|---|"]
            lines += [f"| {k.upper()} | {v['total']} | {v['success']} | {v['failed']} | {_fmt(v['availabilityPct'])} | "
                      f"{_fmt(v['p95LatencyMs'])} |" for k, v in content.items()]
        elif sid == "availability-phases":
            if "targets" not in content:
                lines.append(content["note"])
            else:
                lines += [f"Outage observed on {content['node']}: {content['outageStart']} -> {content['outageEnd']} "
                          f"({_fmt(content['outageSeconds'])}s, NotReady to Ready).", "",
                          "| Scenario | Phase | Total | Success | Failed | Availability % |", "|---|---|---|---|---|---|"]
                for k, phases_by_name in content["targets"].items():
                    lines += [f"| {k.upper()} | {name} | {v['total']} | {v['success']} | {v['failed']} | {_fmt(v['availabilityPct'])} |"
                              for name, v in phases_by_name.items()]
        elif sid == "recovery":
            lines += [f"- {d['node']}: {d['label']} = {_fmt(d['seconds'])}s ({d['start']} -> {d['end']})"
                      for d in content["durations"]] or [content["note"]]
        elif sid == "timeline":
            lines += [f"- {m['timestamp']} [{m['kind']}] {m['label']}" + (f" - {m['detail']}" if m.get("detail") else "")
                      for m in content] or ["No markers."]
        lines.append("")
    lines += ["## References", ""] + [f"- [{r['title']}]({r['url']})" for r in data["references"]]
    lines += ["", "## Limitations", ""] + [f"- {item}" for item in data["limitations"]]
    return "\n".join(lines) + "\n"


def render_html(data: dict[str, Any]) -> str:
    esc = html.escape
    color = {"live": "#1d4ed8", "simulation": "#b45309", "replay": "#7e22ce"}[data["mode"]]
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>{esc(data['title'])}</title>",
        "<style>body{font-family:Segoe UI,Arial,sans-serif;margin:2rem;max-width:1000px;color:#111}"
        "table{border-collapse:collapse;width:100%;margin:.5rem 0}td,th{border:1px solid #ccc;padding:4px 8px;"
        "font-size:.9rem;text-align:left}.banner{color:#fff;padding:.6rem 1rem;border-radius:6px}"
        ".tag{font-size:.75rem;padding:2px 8px;border-radius:10px;color:#fff;margin-left:.5rem}</style></head><body>",
        f"<div class='banner' style='background:{color}' data-testid='report-banner'>"
        f"{esc(data['sourceLabel'].upper())}{' - ' + esc(data['banner']) if data.get('banner') else ''}</div>",
        f"<h1>{esc(data['title'])}</h1><p>Generated {esc(data['generatedAt'])}"
        f"{' (customer mode: subscription identifiers masked)' if data['customerMode'] else ''}</p>",
    ]
    if data.get("recording"):
        rec = data["recording"]
        parts.append(f"<p>Recording: <b>{esc(str(rec['name']))}</b> captured from {esc(str(rec['capturedFrom']))}</p>")
    for sec in data["sections"]:
        parts.append(f"<h2>{esc(sec['title'])}<span class='tag' style='background:{color}'>{esc(sec['sourceLabel'])}</span></h2>")
        content, sid = sec["content"], sec["id"]
        if sid == "cluster":
            parts.append("<table>" + "".join(
                f"<tr><th>{esc(k)}</th><td>{esc(_fmt(v))}</td></tr>" for k, v in content.items()
                if not isinstance(v, dict)) + "</table>")
        elif sid == "nodes":
            parts.append("<table><tr><th>Node</th><th>Zone</th><th>SKU</th><th>Status</th><th>Pods</th><th>Ready since</th></tr>"
                         + "".join(f"<tr><td>{esc(n['name'])}</td><td>{esc(_fmt(n['zone']))}</td><td>{esc(_fmt(n['vmSku']))}</td>"
                                   f"<td>{esc(n['status'])}</td><td>{n['podCount']}</td><td>{esc(_fmt(n['readyTransitionTime']))}</td></tr>"
                                   for n in content) + "</table>")
        elif sid == "lifecycle":
            parts.append(f"<p><i>{esc(content['note'])}</i></p><table><tr><th>Stage</th><th>Status</th><th>Evidence</th></tr>"
                         + "".join(f"<tr><td>{esc(s['label'])}</td><td>{esc(s['status'])}</td><td>{esc(_fmt(s.get('evidence')))}</td></tr>"
                                   for s in content["stages"]) + "</table>")
        elif sid == "auto-repair-events":
            parts.append(f"<p>{content['count']} repair-related events, {content['aksAutoRepairCount']} from aks-auto-repair.</p>"
                         "<table><tr><th>Time</th><th>Reason</th><th>Component</th><th>Node</th><th>Message</th></tr>"
                         + "".join(f"<tr><td>{esc(e['timestamp'])}</td><td>{esc(e['reason'])}</td><td>{esc(e['component'])}</td>"
                                   f"<td>{esc(_fmt(e['node']))}</td><td>{esc(e['message'])}</td></tr>" for e in content["events"])
                         + "</table>")
        elif sid == "availability":
            parts.append("<table><tr><th>Scenario</th><th>Total</th><th>Success</th><th>Failed</th><th>Availability %</th><th>p95 ms</th></tr>"
                         + "".join(f"<tr><td>{k.upper()}</td><td>{v['total']}</td><td>{v['success']}</td><td>{v['failed']}</td>"
                                   f"<td>{esc(_fmt(v['availabilityPct']))}</td><td>{esc(_fmt(v['p95LatencyMs']))}</td></tr>"
                                   for k, v in content.items()) + "</table>")
        elif sid == "availability-phases":
            if "targets" not in content:
                parts.append(f"<p>{esc(content['note'])}</p>")
            else:
                parts.append(f"<p>Outage observed on {esc(content['node'])}: {esc(content['outageStart'])} &rarr; "
                             f"{esc(content['outageEnd'])} ({esc(_fmt(content['outageSeconds']))}s, NotReady to Ready).</p>"
                             "<table data-testid='availability-phases'><tr><th>Scenario</th><th>Phase</th><th>Total</th><th>Success</th>"
                             "<th>Failed</th><th>Availability %</th></tr>"
                             + "".join(f"<tr><td>{k.upper()}</td><td>{esc(name)}</td><td>{v['total']}</td><td>{v['success']}</td>"
                                       f"<td>{v['failed']}</td><td>{esc(_fmt(v['availabilityPct']))}</td></tr>"
                                       for k, by_name in content["targets"].items() for name, v in by_name.items()) + "</table>")
        elif sid == "recovery":
            parts.append("<ul>" + "".join(f"<li>{esc(d['node'])}: {esc(d['label'])} = {esc(_fmt(d['seconds']))}s "
                                          f"({esc(d['start'])} &rarr; {esc(d['end'])})</li>" for d in content["durations"])
                         + "</ul>" if content["durations"] else f"<p>{esc(content['note'])}</p>")
        elif sid == "timeline":
            parts.append("<ul>" + "".join(f"<li>{esc(m['timestamp'])} [{esc(m['kind'])}] {esc(m['label'])}"
                                          f"{' - ' + esc(m['detail']) if m.get('detail') else ''}</li>" for m in content)
                         + "</ul>" if content else "<p>No markers.</p>")
    parts.append("<h2>References</h2><ul>" + "".join(
        f"<li><a href='{esc(r['url'])}'>{esc(r['title'])}</a></li>" for r in data["references"]) + "</ul>")
    parts.append("<h2>Limitations</h2><ul>" + "".join(f"<li>{esc(item)}</li>" for item in data["limitations"]) + "</ul>")
    parts.append("</body></html>")
    return "".join(parts)


def render(data: dict[str, Any], fmt: str) -> tuple[str, str, str]:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    name = f"aks-autorepair-report-{data['mode']}-{stamp}"
    if fmt == "json":
        return render_json(data), "application/json", f"{name}.json"
    if fmt == "md":
        return render_md(data), "text/markdown", f"{name}.md"
    return render_html(data), "text/html", f"{name}.html"
