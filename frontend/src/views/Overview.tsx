import { useEffect, useState } from "react";
import { DataGate } from "../components/DataGate";
import { Card, KpiCard, Notice, PageHeader, SourceBadge } from "../components/ui";
import { formatAvailability, formatDuration, formatMs, formatPct, formatTime } from "../lib/format";
import { computeRecovery } from "../lib/timeline";
import type { Snapshot } from "../types";

function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function RecoverySummary({ snapshot }: { snapshot: Snapshot }) {
  const now = useNow();
  const r = computeRecovery(snapshot.timeline, now);
  if (r.state === "none") {
    return (
      <p className="text-sm text-muted" data-testid="recovery-duration">
        No node failure observed in the current timeline window, so no recovery duration can be computed.
      </p>
    );
  }
  return (
    <p className="text-sm" data-testid="recovery-duration" data-state={r.state}>
      <span className="font-semibold">Observed recovery duration{r.node ? ` (${r.node})` : ""}: </span>
      {r.state === "recovered" ? (
        <span className="tabular-nums">{formatDuration(r.seconds ?? 0)}</span>
      ) : (
        <span className="tabular-nums">{formatDuration(r.seconds ?? 0)} and counting – not yet recovered</span>
      )}
      <span className="block text-xs text-muted">
        Measured from the timeline markers in this run; AKS auto-repair timing is best effort and not an SLA.
      </span>
    </p>
  );
}

export function Overview() {
  return (
    <>
      <PageHeader
        title="Overview"
        subtitle="Cluster health, workload availability and HTTP experience at a glance. Values are computed from real counters in the active data source."
      />
      <DataGate>{(s) => <OverviewBody s={s} />}</DataGate>
    </>
  );
}

function OverviewBody({ s }: { s: Snapshot }) {
  const o = s.overview;
  const unhealthy = o.notReadyNodes + o.repairingNodes;
  return (
    <div className="space-y-4">
      <Card aria-label="Cluster identity">
        <div className="flex items-center justify-between">
          <h2 className="h-section">Cluster</h2>
          <SourceBadge source={o.source} simulatedLabel={false} />
        </div>
        <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-5">
          {[
            ["Subscription", o.subscriptionName, "kpi-subscription"],
            ["Resource group", o.resourceGroup, "kpi-resource-group"],
            ["Cluster", o.clusterName, "kpi-cluster"],
            ["Region", o.region, "kpi-region"],
            ["Kubernetes version", o.kubernetesVersion, "kpi-k8s-version"],
          ].map(([k, v, id]) => (
            <div key={id} data-testid={id} className="min-w-0">
              <dt className="text-xs font-medium uppercase tracking-wide text-muted">{k}</dt>
              <dd className="truncate text-sm font-medium" title={v}>
                {v || "n/a"}
              </dd>
            </div>
          ))}
        </dl>
      </Card>

      {o.activeRepair && (
        <Notice tone="warn" testId="active-repair-banner" role="status">
          <strong>Active node repair in progress</strong> – {o.repairingNodes} node(s) currently reported as Repairing. See
          the Topology and Auto-Repair Lifecycle views.
        </Notice>
      )}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
        <KpiCard testId="kpi-total-nodes" label="Total nodes" value={o.totalNodes} />
        <KpiCard testId="kpi-healthy-nodes" label="Healthy nodes" value={o.readyNodes} tone={o.readyNodes === o.totalNodes ? "good" : "warn"} />
        <KpiCard
          testId="kpi-notready-nodes"
          label="NotReady nodes"
          value={o.notReadyNodes}
          tone={o.notReadyNodes > 0 ? "bad" : "default"}
          hint={unhealthy > o.notReadyNodes ? `${o.repairingNodes} repairing` : undefined}
        />
        <KpiCard
          testId="kpi-active-repair"
          label="Active repair"
          value={o.activeRepair ? "Yes" : "No"}
          tone={o.activeRepair ? "warn" : "default"}
        />
        <KpiCard testId="kpi-total-pods" label="Total pods" value={o.totalPods} />
        <KpiCard
          testId="kpi-replicas"
          label="Available replicas"
          value={
            <span className="text-xl">
              A {o.replicas.a.available}/{o.replicas.a.desired} · B {o.replicas.b.available}/{o.replicas.b.desired}
            </span>
          }
          hint="available / desired"
        />
        <KpiCard
          testId="kpi-availability"
          label="Application availability"
          value={
            <span className="text-xl">
              A {formatAvailability(o.availability.a)} · B {formatAvailability(o.availability.b)}
            </span>
          }
          hint={`successful / total requests, last ${o.http.windowSeconds}s; n/a = no requests`}
        />
        <KpiCard testId="kpi-success-rate" label="HTTP success rate" value={formatPct(o.http.successRatePct, 2)} tone="good" />
        <KpiCard
          testId="kpi-failure-rate"
          label="HTTP failure rate"
          value={formatPct(o.http.failureRatePct, 2)}
          tone={o.http.failureRatePct ? "bad" : "default"}
        />
        <KpiCard testId="kpi-avg-latency" label="Avg latency" value={formatMs(o.http.avgLatencyMs)} />
        <KpiCard testId="kpi-p95" label="P95 latency" value={formatMs(o.http.p95LatencyMs)} />
        <KpiCard
          testId="kpi-last-refresh"
          label="Last telemetry refresh"
          value={formatTime(o.refreshedAt)}
          hint={<span>source: {o.source}</span>}
        />
      </div>

      <Card aria-label="Recovery">
        <h2 className="h-section mb-2">Recovery</h2>
        <RecoverySummary snapshot={s} />
      </Card>

      <Card aria-label="Latest events">
        <h2 className="h-section mb-2">Latest events</h2>
        {s.events.length === 0 ? (
          <p className="text-sm text-muted">No events in the current data source yet.</p>
        ) : (
          <ul className="divide-y divide-slate-200 dark:divide-slate-700">
            {s.events.slice(0, 6).map((e) => (
              <li key={e.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                <span className="tabular-nums text-muted">{formatTime(e.timestamp)}</span>
                <span className="font-medium">{e.reason}</span>
                {e.node && <span className="text-muted">{e.node}</span>}
                <span className="min-w-0 flex-1 truncate text-muted" title={e.message}>
                  {e.message}
                </span>
                <SourceBadge source={e.source} />
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
