import { DataGate } from "../components/DataGate";
import { PageHeader, SourceBadge, StatusBadge } from "../components/ui";
import { formatDateTime, formatPct, formatTime } from "../lib/format";
import { statusStyle } from "../lib/status";
import type { NodeInfo, PodInfo, Snapshot } from "../types";

function Meter({ label, value }: { label: string; value: number | null }) {
  return (
    <div>
      <div className="flex justify-between text-xs text-muted">
        <span>{label}</span>
        <span className="tabular-nums">{value === null ? "n/a" : formatPct(value, 0)}</span>
      </div>
      <div
        className="mt-1 h-1.5 overflow-hidden rounded bg-slate-200 dark:bg-slate-700"
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value ?? undefined}
        aria-valuetext={value === null ? "not available" : `${Math.round(value)} percent`}
      >
        {value !== null && <div className="h-full bg-azure-500" style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />}
      </div>
    </div>
  );
}

const SCENARIO_LABEL: Record<PodInfo["scenario"], string> = {
  a: "App A",
  b: "App B",
  tools: "Tools",
  system: "System",
};

function PodChip({ pod }: { pod: PodInfo }) {
  const ok = pod.ready && pod.phase === "Running";
  return (
    <li
      className={`flex items-center justify-between gap-2 rounded border px-2 py-1 text-xs ${
        ok
          ? "border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-800"
          : "border-red-300 bg-red-50 dark:border-red-700 dark:bg-red-900/30"
      }`}
      data-testid={`pod-${pod.name}`}
    >
      <span className="min-w-0 truncate font-mono" title={`${pod.namespace}/${pod.name}`}>
        <span className="mr-1 rounded bg-azure-100 px-1 font-sans font-semibold text-azure-800 dark:bg-azure-900 dark:text-azure-100">
          {SCENARIO_LABEL[pod.scenario]}
        </span>
        {pod.name}
      </span>
      <span className="flex flex-none items-center gap-1 text-muted">
        <span>{ok ? "Ready" : pod.phase}</span>
        {pod.restarts > 0 && <span title="container restarts">↻{pod.restarts}</span>}
      </span>
    </li>
  );
}

function NodeCard({ node, pods }: { node: NodeInfo; pods: PodInfo[] }) {
  const st = statusStyle(node.status);
  const demo = pods.filter((p) => p.scenario === "a" || p.scenario === "b");
  const other = pods.filter((p) => p.scenario === "tools" || p.scenario === "system");
  return (
    <article
      className={`card card-pad border-l-4 ${st.border}`}
      data-testid={`node-card-${node.name}`}
      aria-label={`Node ${node.name}, ${node.status}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="break-all text-base font-semibold" title={node.name}>
            {node.name}
          </h3>
          <p className="text-xs text-muted">
            Zone {node.zone || "n/a"} · {node.vmSku || "n/a"} · {node.kubeletVersion || "n/a"}
          </p>
        </div>
        <StatusBadge status={node.status} testId={`node-status-${node.name}`} />
      </div>

      {node.activeRepair && (
        <div
          className="mt-3 rounded border border-orange-400 bg-orange-50 px-2 py-1 text-sm text-orange-900 dark:border-orange-600 dark:bg-orange-900/30 dark:text-orange-100"
          data-testid={`node-repair-${node.name}`}
        >
          Active repair: <strong>{node.activeRepair.action}</strong> since {formatTime(node.activeRepair.startedAt)}
        </div>
      )}
      {(node.unschedulable || node.taints.length > 0) && (
        <p className="mt-2 text-xs text-muted">
          {node.unschedulable && <span className="mr-2 font-semibold">Cordoned</span>}
          {node.taints.length > 0 && <span>Taints: {node.taints.join(", ")}</span>}
        </p>
      )}

      <div className="mt-3 grid grid-cols-2 gap-3">
        <Meter label="CPU" value={node.cpuPct} />
        <Meter label="Memory" value={node.memPct} />
      </div>

      <dl className="mt-3 grid grid-cols-3 gap-2 text-center text-sm">
        <div className="rounded bg-slate-100 py-1 dark:bg-slate-800">
          <dt className="text-xs text-muted">Pods</dt>
          <dd className="font-semibold tabular-nums">{node.podCount}</dd>
        </div>
        <div className="rounded bg-slate-100 py-1 dark:bg-slate-800">
          <dt className="text-xs text-muted">App A replicas</dt>
          <dd className="font-semibold tabular-nums">{node.appReplicas.a}</dd>
        </div>
        <div className="rounded bg-slate-100 py-1 dark:bg-slate-800">
          <dt className="text-xs text-muted">App B replicas</dt>
          <dd className="font-semibold tabular-nums">{node.appReplicas.b}</dd>
        </div>
      </dl>
      <p className="mt-2 text-xs text-muted">
        Readiness transition: <span className="font-medium">{formatDateTime(node.readyTransitionTime)}</span>
      </p>

      <div className="mt-3">
        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Pods on this node</h4>
        {demo.length === 0 ? (
          <p className="text-xs text-muted">No demo app pods scheduled here.</p>
        ) : (
          <ul className="space-y-1">
            {demo.map((p) => (
              <PodChip key={p.name} pod={p} />
            ))}
          </ul>
        )}
        {other.length > 0 && (
          <details className="mt-2 text-xs">
            <summary className="cursor-pointer text-muted">
              Tools &amp; system pods ({other.length})
            </summary>
            <ul className="mt-1 space-y-1">
              {other.map((p) => (
                <PodChip key={p.name} pod={p} />
              ))}
            </ul>
          </details>
        )}
      </div>
      <div className="mt-3">
        <SourceBadge source={node.source} />
      </div>
    </article>
  );
}

function TopologyBody({ s }: { s: Snapshot }) {
  const nodes = [...s.nodes].sort((a, b) => (a.zone + a.name).localeCompare(b.zone + b.name));
  if (nodes.length === 0) {
    return <p className="text-muted">No nodes reported by the current data source.</p>;
  }
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
      {nodes.map((n) => (
        <NodeCard key={n.name} node={n} pods={s.pods.filter((p) => p.node === n.name)} />
      ))}
    </div>
  );
}

export function Topology() {
  return (
    <>
      <PageHeader
        title="Topology"
        subtitle="Nodes across availability zones, their status and the application pods scheduled on each. Pod colours: red = not ready."
      />
      <div className="mb-3 flex flex-wrap gap-3 text-xs" aria-label="Status colour legend">
        {(["Ready", "NotReady", "Repairing", "Recovered", "Unknown"] as const).map((k) => (
          <span key={k} className="inline-flex items-center gap-1">
            <span className={`h-3 w-3 rounded-full ${statusStyle(k).dot}`} aria-hidden="true" />
            {k}
          </span>
        ))}
      </div>
      <DataGate>{(s) => <TopologyBody s={s} />}</DataGate>
    </>
  );
}
