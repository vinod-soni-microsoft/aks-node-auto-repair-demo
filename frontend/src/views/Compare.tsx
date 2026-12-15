import { DataGate } from "../components/DataGate";
import { Card, Notice, PageHeader } from "../components/ui";
import { formatAvailability, formatMs } from "../lib/format";
import type { Snapshot } from "../types";

function ScenarioColumn({ s, k }: { s: Snapshot; k: "a" | "b" }) {
  const t = s.metrics.targets[k];
  const rep = s.overview.replicas[k];
  const pods = s.pods.filter((p) => p.scenario === k);
  const nodeZone = new Map(s.nodes.map((n) => [n.name, n.zone]));
  const zones = [...new Set(pods.map((p) => nodeZone.get(p.node)).filter(Boolean))].sort();
  const nodesUsed = [...new Set(pods.map((p) => p.node))];
  const title = k === "a" ? "Scenario A – single replica" : "Scenario B – resilient";
  const desc =
    k === "a"
      ? "1 replica, no PDB, no topology spread. A node failure that hosts the pod interrupts the app until it is rescheduled."
      : "3 replicas spread across zones and nodes, PodDisruptionBudget (minAvailable 2), probes and graceful shutdown.";
  const rows: Array<[string, string, string]> = [
    ["Availability", formatAvailability(t?.availabilityPct), `compare-${k}-availability`],
    ["Failed requests", String(t?.failed ?? 0), `compare-${k}-failed`],
    ["Total requests", String(t?.total ?? 0), `compare-${k}-total`],
    ["Replicas (available / desired)", `${rep.available} / ${rep.desired}`, `compare-${k}-replicas`],
    ["Avg latency", formatMs(t?.avgLatencyMs), `compare-${k}-avg`],
    ["P95 latency", formatMs(t?.p95LatencyMs), `compare-${k}-p95`],
    ["Zones used", zones.length ? zones.join(", ") : "n/a", `compare-${k}-zones`],
    ["Nodes used", nodesUsed.length ? String(nodesUsed.length) : "n/a", `compare-${k}-nodes`],
  ];
  return (
    <Card testId={`compare-${k}`} aria-label={title}>
      <h2 className="h-section">{title}</h2>
      <p className="mt-1 text-sm text-muted">{desc}</p>
      <dl className="mt-4 divide-y divide-slate-200 dark:divide-slate-700">
        {rows.map(([label, value, id]) => (
          <div key={id} className="flex items-baseline justify-between gap-3 py-2">
            <dt className="text-sm text-muted">{label}</dt>
            <dd className="text-lg font-semibold tabular-nums" data-testid={id}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
      <h3 className="mt-3 text-xs font-semibold uppercase tracking-wide text-muted">Pods</h3>
      <ul className="mt-1 space-y-1 text-xs">
        {pods.length === 0 && <li className="text-muted">No pods reported.</li>}
        {pods.map((p) => (
          <li key={p.name} className="flex justify-between gap-2 font-mono">
            <span className="truncate">{p.name}</span>
            <span className="text-muted">
              {p.node} · {p.ready ? "Ready" : p.phase}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function Compare() {
  return (
    <>
      <PageHeader
        title="Compare: Scenario A vs Scenario B"
        subtitle="The same load is sent to both applications, so the effect of a disruption on each design can be compared side by side."
      />
      <DataGate>
        {(s) => (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2" data-testid="compare-grid">
              <ScenarioColumn s={s} k="a" />
              <ScenarioColumn s={s} k="b" />
            </div>
            <Notice tone="info" testId="compare-pdb-note">
              <strong>Important:</strong> PodDisruptionBudgets protect against <em>voluntary</em> disruptions only (for example
              drains and evictions during upgrades). They do <em>not</em> guarantee availability during <em>involuntary</em> node
              failures. Replicas, topology spread across zones, probes and graceful termination are what keep an app available when
              a node fails unexpectedly. Results above are observed in the current data source only and are not a guarantee.
            </Notice>
          </div>
        )}
      </DataGate>
    </>
  );
}
