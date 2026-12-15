import { useEffect, useMemo, useState } from "react";
import { api, downloadEvents } from "../api/client";
import { useApp } from "../AppContext";
import { DataGate } from "../components/DataGate";
import { Card, Notice, PageHeader, SourceBadge } from "../components/ui";
import { describeError } from "../hooks/useDashboard";
import { formatDateTime } from "../lib/format";
import type { EventInfo, Mode, Severity, Snapshot } from "../types";

const SEV_CLS: Record<Severity, string> = {
  info: "bg-slate-200 text-slate-900 dark:bg-slate-700 dark:text-slate-100",
  warning: "bg-amber-200 text-amber-950 dark:bg-amber-900/50 dark:text-amber-100",
  error: "bg-red-200 text-red-950 dark:bg-red-900/50 dark:text-red-100",
};

export function filterEvents(
  events: EventInfo[],
  f: { reason: string; severity: string; node: string; q: string },
): EventInfo[] {
  const q = f.q.trim().toLowerCase();
  return events.filter((e) => {
    if (f.reason && e.reason !== f.reason) return false;
    if (f.severity && e.severity !== f.severity) return false;
    if (f.node && e.node !== f.node) return false;
    if (q) {
      const hay = `${e.reason} ${e.message} ${e.node ?? ""} ${e.object} ${e.component} ${e.namespace}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function useFullEvents(mode: Mode, fallback: EventInfo[]) {
  const [events, setEvents] = useState<EventInfo[] | null>(null);
  useEffect(() => {
    setEvents(null);
    let cancelled = false;
    const load = () =>
      api
        .events(mode, 500)
        .then((e) => !cancelled && setEvents(e))
        .catch(() => undefined);
    void load();
    const id = setInterval(load, 4000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [mode]);
  return events ?? fallback;
}

function EventsBody({ s }: { s: Snapshot }) {
  const { mode } = useApp();
  const events = useFullEvents(mode, s.events);
  const [reason, setReason] = useState("");
  const [severity, setSeverity] = useState("");
  const [node, setNode] = useState("");
  const [q, setQ] = useState("");
  const [exportMsg, setExportMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const [exporting, setExporting] = useState(false);

  const reasons = useMemo(() => [...new Set(events.map((e) => e.reason))].sort(), [events]);
  const nodes = useMemo(() => [...new Set(events.map((e) => e.node).filter((n): n is string => !!n))].sort(), [events]);
  const filtered = useMemo(() => filterEvents(events, { reason, severity, node, q }), [events, reason, severity, node, q]);

  const doExport = async (format: "json" | "csv") => {
    setExporting(true);
    setExportMsg(null);
    try {
      const r = await downloadEvents(mode, format);
      setExportMsg({ tone: "success", text: `Exported ${r.filename}` });
    } catch (e) {
      setExportMsg({ tone: "error", text: `Export failed: ${describeError(e)}` });
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-3">
      <Card aria-label="Event filters">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="ev-search" className="block text-xs font-medium text-muted">
              Search
            </label>
            <input
              id="ev-search"
              data-testid="events-search"
              type="search"
              className="input w-56"
              placeholder="Search message, node, object…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="ev-reason" className="block text-xs font-medium text-muted">
              Reason
            </label>
            <select
              id="ev-reason"
              data-testid="events-filter-reason"
              className="input"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            >
              <option value="">All reasons</option>
              {reasons.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="ev-sev" className="block text-xs font-medium text-muted">
              Severity
            </label>
            <select
              id="ev-sev"
              data-testid="events-filter-severity"
              className="input"
              value={severity}
              onChange={(e) => setSeverity(e.target.value)}
            >
              <option value="">All severities</option>
              <option value="info">info</option>
              <option value="warning">warning</option>
              <option value="error">error</option>
            </select>
          </div>
          <div>
            <label htmlFor="ev-node" className="block text-xs font-medium text-muted">
              Node
            </label>
            <select
              id="ev-node"
              data-testid="events-filter-node"
              className="input"
              value={node}
              onChange={(e) => setNode(e.target.value)}
            >
              <option value="">All nodes</option>
              {nodes.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </div>
          <div className="ml-auto flex gap-2" data-testid="events-export">
            <button type="button" className="btn-secondary" disabled={exporting} onClick={() => doExport("json")} data-testid="events-export-json">
              Export JSON
            </button>
            <button type="button" className="btn-secondary" disabled={exporting} onClick={() => doExport("csv")} data-testid="events-export-csv">
              Export CSV
            </button>
          </div>
        </div>
        <div aria-live="polite" className="mt-2 text-sm">
          {exportMsg && <Notice tone={exportMsg.tone}>{exportMsg.text}</Notice>}
        </div>
      </Card>

      <div className="card overflow-x-auto">
        <table className="w-full min-w-[56rem] text-left text-sm" data-testid="events-table">
          <caption className="px-4 py-2 text-left text-xs text-muted">
            Showing {filtered.length} of {events.length} events, newest first. Events from the AKS node auto-repair component
            are highlighted.
          </caption>
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-muted dark:bg-slate-800">
            <tr>
              <th scope="col" className="px-3 py-2">Time</th>
              <th scope="col" className="px-3 py-2">Node</th>
              <th scope="col" className="px-3 py-2">Reason</th>
              <th scope="col" className="px-3 py-2">Message</th>
              <th scope="col" className="px-3 py-2">Severity</th>
              <th scope="col" className="px-3 py-2">Component</th>
              <th scope="col" className="px-3 py-2">Source</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-8 text-center text-muted" data-testid="events-empty">
                  {events.length === 0 ? "No events recorded yet in this data source." : "No events match the current filters."}
                </td>
              </tr>
            )}
            {filtered.map((e) => (
              <tr
                key={e.id}
                data-testid={`event-row-${e.id}`}
                data-auto-repair={e.isAksAutoRepair}
                className={`border-t border-slate-200 align-top dark:border-slate-700 ${
                  e.isAksAutoRepair ? "bg-orange-50 dark:bg-orange-900/20" : ""
                }`}
              >
                <td className="whitespace-nowrap px-3 py-2 tabular-nums">{formatDateTime(e.timestamp)}</td>
                <td className="px-3 py-2">{e.node ?? "–"}</td>
                <td className="px-3 py-2 font-medium">
                  {e.reason}
                  {e.isAksAutoRepair && (
                    <span className="badge ml-2 bg-orange-600 text-white" title="Reported by the aks-auto-repair component">
                      AKS AUTO-REPAIR
                    </span>
                  )}
                </td>
                <td className="px-3 py-2">{e.message}</td>
                <td className="px-3 py-2">
                  <span className={`badge ${SEV_CLS[e.severity] ?? SEV_CLS.info}`}>{e.severity}</span>
                </td>
                <td className="px-3 py-2 font-mono text-xs">{e.component}</td>
                <td className="px-3 py-2">
                  <SourceBadge source={e.source} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function Events() {
  return (
    <>
      <PageHeader
        title="Events"
        subtitle="Kubernetes and node events. Only events reported by the aks-auto-repair component are marked as AKS auto-repair; simulated events are always labelled SIMULATED."
      />
      <DataGate>{(s) => <EventsBody s={s} />}</DataGate>
    </>
  );
}
