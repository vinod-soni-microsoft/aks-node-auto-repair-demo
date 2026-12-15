import type { ReactElement } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { classifyMarker, MARKER_COLORS, type MarkerClass } from "../lib/timeline";
import type { PerfPoint, ReplicaPoint } from "../lib/chartData";
import type { HistoryPoint } from "../hooks/useDashboard";
import type { TimelineMarker } from "../types";

const GRID = "rgba(128,128,128,0.25)";
const tick = { fill: "currentColor", fontSize: 11 };
const tooltipStyle = {
  contentStyle: { background: "var(--tt-bg)", color: "var(--tt-fg)", border: "1px solid var(--tt-border)", borderRadius: 6, fontSize: 12 },
  labelStyle: { color: "var(--tt-fg)" },
};
const fmtT = (v: number) => new Date(v).toLocaleTimeString([], { hour12: false });
const fmtPctTip = (v: unknown) => (typeof v === "number" ? `${v.toFixed(2)}%` : "n/a");
const fmtMsTip = (v: unknown) => (typeof v === "number" ? `${v.toFixed(1)} ms` : "n/a");
const timeAxis = (domain?: [number | string, number | string]) => (
  <XAxis
    dataKey="t"
    type="number"
    scale="time"
    domain={domain ?? ["dataMin", "dataMax"]}
    tickFormatter={fmtT}
    tick={tick}
    minTickGap={40}
  />
);

export function ChartCard({
  testId,
  title,
  description,
  summary,
  empty,
  children,
}: {
  testId: string;
  title: string;
  description?: string;
  summary: string;
  empty?: boolean;
  children: ReactElement;
}) {
  return (
    <section className="card card-pad text-slate-600 dark:text-slate-300" data-testid={testId} aria-label={title}>
      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-50">{title}</h3>
      {description && <p className="text-xs text-muted">{description}</p>}
      {empty ? (
        <div className="flex h-56 items-center justify-center text-sm text-muted" data-testid={`${testId}-empty`}>
          No data yet in this window.
        </div>
      ) : (
        <div className="mt-2 h-56 w-full" role="img" aria-label={`${title}. ${summary}`}>
          <ResponsiveContainer width="100%" height="100%">
            {children}
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}

export function rpsChart(data: PerfPoint[]) {
  return (
    <AreaChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} allowDecimals />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} formatter={(v: number) => v.toFixed(2)} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
      <Area type="monotone" dataKey="success" name="Successful req/s" stackId="1" stroke="#107c10" fill="#107c10" fillOpacity={0.45} isAnimationActive={false} />
      <Area type="monotone" dataKey="failed" name="Failed req/s" stackId="1" stroke="#d13438" fill="#d13438" fillOpacity={0.6} isAnimationActive={false} />
    </AreaChart>
  );
}

export function availabilityChart(data: PerfPoint[]) {
  return (
    <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} domain={[0, 100]} unit="%" />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} formatter={fmtPctTip} />
      <Line type="monotone" dataKey="availability" name="Availability" stroke="#0078d4" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
    </LineChart>
  );
}

export function latencyChart(data: PerfPoint[]) {
  return (
    <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} unit=" ms" />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} formatter={fmtMsTip} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
      <Line type="monotone" dataKey="avgLatencyMs" name="Avg latency" stroke="#0078d4" strokeWidth={2} dot={false} isAnimationActive={false} />
      <Line type="monotone" dataKey="p95LatencyMs" name="P95 latency" stroke="#ca5010" strokeWidth={2} dot={false} isAnimationActive={false} />
    </LineChart>
  );
}

export function statusCodeChart(data: Array<{ code: string; count: number }>) {
  return (
    <BarChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      <XAxis dataKey="code" tick={tick} />
      <YAxis tick={tick} allowDecimals={false} />
      <Tooltip {...tooltipStyle} />
      <Bar dataKey="count" name="Requests" fill="#0078d4" isAnimationActive={false} />
    </BarChart>
  );
}

export function replicasChart(data: ReplicaPoint[]) {
  return (
    <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} allowDecimals={false} domain={[0, "dataMax + 1"]} />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
      <Line type="stepAfter" dataKey="desired" name="Desired" stroke="#737373" strokeDasharray="5 3" strokeWidth={2} dot={false} isAnimationActive={false} />
      <Line type="stepAfter" dataKey="available" name="Available" stroke="#107c10" strokeWidth={2} dot={false} isAnimationActive={false} />
      <Line type="stepAfter" dataKey="running" name="Running &amp; ready" stroke="#0078d4" strokeWidth={2} dot={false} isAnimationActive={false} />
    </LineChart>
  );
}

export function nodeHealthChart(data: HistoryPoint[]) {
  return (
    <AreaChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} allowDecimals={false} />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
      <Area type="stepAfter" dataKey="readyNodes" name="Healthy (Ready)" stackId="n" stroke="#107c10" fill="#107c10" fillOpacity={0.45} isAnimationActive={false} />
      <Area type="stepAfter" dataKey="unhealthyNodes" name="Unhealthy" stackId="n" stroke="#d13438" fill="#d13438" fillOpacity={0.6} isAnimationActive={false} />
    </AreaChart>
  );
}

export function restartsChart(data: HistoryPoint[]) {
  return (
    <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis()}
      <YAxis tick={tick} allowDecimals={false} />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
      <Line type="stepAfter" dataKey="restarts" name="Container restarts (total)" stroke="#ca5010" strokeWidth={2} dot={false} isAnimationActive={false} />
      <Line type="stepAfter" dataKey="notReadyPods" name="Pods not ready / rescheduling" stroke="#8764b8" strokeWidth={2} dot={false} isAnimationActive={false} />
    </LineChart>
  );
}

const MARKER_LABEL: Record<MarkerClass, string> = {
  failure: "Failure",
  repair_start: "Repair start",
  repair_end: "Repair end",
  repair_error: "Repair error",
  dip: "Availability dip",
  recovery: "Recovered",
  other: "Event",
};

export function markerLabel(m: TimelineMarker): string {
  return MARKER_LABEL[classifyMarker(m)];
}

export function timelineChart(data: PerfPoint[], markers: TimelineMarker[]) {
  const mts = markers.map((m) => Date.parse(m.t)).filter((n) => !Number.isNaN(n));
  const all = [...data.map((d) => d.t), ...mts];
  const domain: [number, number] = [Math.min(...all), Math.max(...all)];
  return (
    <ComposedChart data={data} margin={{ top: 22, right: 16, bottom: 0, left: -8 }}>
      <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
      {timeAxis(domain)}
      <YAxis tick={tick} domain={[0, 100]} unit="%" />
      <Tooltip {...tooltipStyle} labelFormatter={fmtT} formatter={fmtPctTip} />
      <Line type="monotone" dataKey="availability" name="Availability" stroke="#0078d4" strokeWidth={2} dot={false} isAnimationActive={false} />
      {markers.map((m, i) => {
        const x = Date.parse(m.t);
        if (Number.isNaN(x)) return null;
        const cls = classifyMarker(m);
        return (
          <ReferenceLine
            key={m.id ?? `${m.t}-${i}`}
            x={x}
            stroke={MARKER_COLORS[cls]}
            strokeWidth={2}
            strokeDasharray={cls === "dip" ? "2 2" : undefined}
            label={{ value: MARKER_LABEL[cls], position: i % 2 ? "insideTopLeft" : "top", fontSize: 10, fill: MARKER_COLORS[cls] }}
          />
        );
      })}
    </ComposedChart>
  );
}
