import { useMemo, useState } from "react";
import { useApp } from "../AppContext";
import {
  availabilityChart,
  ChartCard,
  latencyChart,
  markerLabel,
  nodeHealthChart,
  replicasChart,
  restartsChart,
  rpsChart,
  statusCodeChart,
  timelineChart,
} from "../components/charts";
import { DataGate } from "../components/DataGate";
import { Card, PageHeader } from "../components/ui";
import { statusCodeData, toPerfPoints, toReplicaPoints } from "../lib/chartData";
import { formatAvailability, formatDateTime, formatMs } from "../lib/format";
import { classifyMarker, MARKER_COLORS } from "../lib/timeline";
import type { Snapshot } from "../types";
import { RecoverySummary } from "./Overview";

function PerformanceBody({ s }: { s: Snapshot }) {
  const { dash } = useApp();
  const [scn, setScn] = useState<"a" | "b">("b");
  const target = s.metrics.targets[scn];
  const perf = useMemo(() => toPerfPoints(target?.series), [target?.series]);
  const replicas = useMemo(() => toReplicaPoints(s.metrics.replicas?.[scn], dash.history, scn), [s.metrics.replicas, dash.history, scn]);
  const codes = statusCodeData(target?.statusCodes);
  const markers = useMemo(
    () => [...s.timeline].sort((a, b) => Date.parse(a.t) - Date.parse(b.t)),
    [s.timeline],
  );
  const last = perf[perf.length - 1];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <div role="radiogroup" aria-label="Scenario" className="inline-flex overflow-hidden rounded-md border border-slate-300 dark:border-slate-600">
          {(["a", "b"] as const).map((k) => (
            <button
              key={k}
              type="button"
              role="radio"
              aria-checked={scn === k}
              data-testid={`perf-scenario-${k}`}
              onClick={() => setScn(k)}
              className={`px-3 py-1.5 text-sm font-medium ${
                scn === k ? "bg-azure-500 text-white" : "bg-white text-slate-800 hover:bg-slate-100 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
              }`}
            >
              {k === "a" ? "Scenario A (single replica)" : "Scenario B (resilient)"}
            </button>
          ))}
        </div>
        <p className="text-sm text-muted">
          Window summary: availability {formatAvailability(target?.availabilityPct)} · avg {formatMs(target?.avgLatencyMs)} · P95{" "}
          {formatMs(target?.p95LatencyMs)} · {target?.total ?? 0} requests
        </p>
      </div>

      <Card aria-label="Observed recovery">
        <h2 className="h-section mb-2">Observed recovery</h2>
        <RecoverySummary snapshot={s} />
      </Card>

      <ChartCard
        testId="chart-timeline"
        title="Common timeline – availability with node failure / repair / recovery markers"
        description="Markers come from /api/timeline. The line is the selected scenario's availability per time bin; gaps mean no requests (n/a)."
        summary={`${markers.length} markers.`}
        empty={perf.length === 0}
      >
        {timelineChart(perf, markers)}
      </ChartCard>
      <Card aria-label="Timeline markers" testId="timeline-markers">
        <h3 className="text-sm font-semibold">Timeline markers</h3>
        {markers.length === 0 ? (
          <p className="text-sm text-muted">No failure, repair or recovery markers in the timeline window.</p>
        ) : (
          <ul className="mt-2 grid gap-1 text-sm sm:grid-cols-2">
            {markers.map((m, i) => (
              <li key={m.id ?? `${m.t}-${i}`} className="flex items-center gap-2">
                <span className="h-3 w-3 flex-none rounded-sm" style={{ background: MARKER_COLORS[classifyMarker(m)] }} aria-hidden="true" />
                <span className="tabular-nums text-muted">{formatDateTime(m.t)}</span>
                <span className="font-medium">{markerLabel(m)}</span>
                <span className="min-w-0 truncate text-muted" title={m.label}>
                  {m.node ? `${m.node} – ` : ""}
                  {m.label}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ChartCard
          testId="chart-rps"
          title="Requests per second – successful vs failed"
          summary={last ? `Latest ${last.success.toFixed(1)} successful and ${last.failed.toFixed(1)} failed per second.` : "No data."}
          empty={perf.length === 0}
        >
          {rpsChart(perf)}
        </ChartCard>
        <ChartCard
          testId="chart-availability"
          title="Availability %"
          description="Successful requests / total requests; gaps = no requests (n/a)."
          summary={last ? `Latest availability ${formatAvailability(last.availability)}.` : "No data."}
          empty={perf.length === 0}
        >
          {availabilityChart(perf)}
        </ChartCard>
        <ChartCard
          testId="chart-latency"
          title="Latency – average and P95"
          summary={last ? `Latest average ${formatMs(last.avgLatencyMs)}, P95 ${formatMs(last.p95LatencyMs)}.` : "No data."}
          empty={perf.length === 0}
        >
          {latencyChart(perf)}
        </ChartCard>
        <ChartCard
          testId="chart-status-codes"
          title="HTTP status codes"
          description="Includes timeout / error buckets from the load generator."
          summary={codes.map((c) => `${c.code}: ${c.count}`).join(", ") || "No data."}
          empty={codes.length === 0}
        >
          {statusCodeChart(codes)}
        </ChartCard>
        <ChartCard
          testId="chart-replicas"
          title="Replicas – running vs desired"
          description={s.metrics.replicas?.[scn]?.length ? undefined : "Observed in this browser session since the mode was selected."}
          summary={replicas.length ? `Latest desired ${replicas[replicas.length - 1].desired}, available ${replicas[replicas.length - 1].available}.` : "No data."}
          empty={replicas.length === 0}
        >
          {replicasChart(replicas)}
        </ChartCard>
        <ChartCard
          testId="chart-nodes"
          title="Healthy vs unhealthy nodes"
          description="Observed in this browser session since the mode was selected."
          summary={dash.history.length ? `Latest ${dash.history[dash.history.length - 1].readyNodes} healthy.` : "No data."}
          empty={dash.history.length === 0}
        >
          {nodeHealthChart(dash.history)}
        </ChartCard>
        <ChartCard
          testId="chart-restarts"
          title="Pod restarts and rescheduling"
          description="Container restarts of demo pods and demo pods currently not ready (e.g. being rescheduled)."
          summary={dash.history.length ? `Latest restarts ${dash.history[dash.history.length - 1].restarts}.` : "No data."}
          empty={dash.history.length === 0}
        >
          {restartsChart(dash.history)}
        </ChartCard>
      </div>
    </div>
  );
}

export function Performance() {
  return (
    <>
      <PageHeader
        title="Performance"
        subtitle="Request, latency and replica behaviour during disruption. Charts only ever show data from the active mode."
      />
      <DataGate>{(s) => <PerformanceBody s={s} />}</DataGate>
    </>
  );
}
