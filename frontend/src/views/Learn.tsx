import type { ReactNode } from "react";
import { Card, Notice, PageHeader } from "../components/ui";

export const LEARN_LINKS = [
  { id: "node-auto-repair", label: "Node auto-repair in AKS", href: "https://learn.microsoft.com/azure/aks/node-auto-repair" },
  { id: "availability-zones", label: "Availability zones in AKS", href: "https://learn.microsoft.com/azure/aks/availability-zones" },
  { id: "monitor-aks", label: "Monitor AKS", href: "https://learn.microsoft.com/azure/aks/monitor-aks" },
  {
    id: "baseline-aks",
    label: "AKS baseline architecture",
    href: "https://learn.microsoft.com/azure/architecture/reference-architectures/containers/aks/baseline-aks",
  },
  { id: "chaos-studio-overview", label: "Azure Chaos Studio overview", href: "https://learn.microsoft.com/azure/chaos-studio/chaos-studio-overview" },
  {
    id: "troubleshoot-notready",
    label: "Troubleshoot node NotReady status",
    href: "https://learn.microsoft.com/troubleshoot/azure/azure-kubernetes/availability-performance/node-not-ready-basic-troubleshooting",
  },
];

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <Card testId={`learn-${id}`} aria-labelledby={`h-${id}`}>
      <h2 id={`h-${id}`} className="h-section">
        {title}
      </h2>
      <div className="mt-2 space-y-2 text-sm leading-relaxed">{children}</div>
    </Card>
  );
}

const Code = ({ children }: { children: ReactNode }) => (
  <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-xs dark:bg-slate-800">{children}</code>
);

export function Learn() {
  return (
    <>
      <PageHeader
        title="Learn: AKS node auto-repair"
        subtitle="Educational summary of the documented behaviour (Microsoft Learn). Timings are documented defaults, best effort – never an SLA."
      />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section id="what" title="What is node auto-repair?">
          <p>
            AKS continuously monitors the health of worker nodes and, when a node becomes unhealthy, performs repair actions on
            its own. It is enabled by default on AKS Standard and AKS Automatic clusters. Repair is performed by the AKS service
            under the user <Code>aks-remediator</Code>.
          </p>
        </Section>

        <Section id="why" title="Why does it exist?">
          <p>
            Nodes can become <Code>NotReady</Code> because of kubelet, runtime, resource exhaustion or VM problems. Auto-repair
            reduces the manual effort of rebooting or reimaging nodes and shortens the time a cluster runs with reduced capacity.
          </p>
        </Section>

        <Section id="detection" title="How is an unhealthy node detected?">
          <ul className="list-disc space-y-1 pl-5">
            <li>
              The node reports <Code>NotReady</Code> on consecutive checks within a <strong>10-minute</strong> window, or
            </li>
            <li>the node reports no status at all for <strong>10 minutes</strong>.</li>
          </ul>
        </Section>

        <Section id="remediation" title="What does AKS do about it?">
          <p>If the node stays unhealthy for at least <strong>5 minutes</strong>, AKS runs, in order:</p>
          <ol className="list-decimal space-y-1 pl-5">
            <li>
              <strong>Reboot</strong> the node.
            </li>
            <li>
              If still unhealthy: <strong>reimage</strong> the node.
            </li>
            <li>
              If still unhealthy and it is a Linux node: <strong>redeploy</strong> the node.
            </li>
          </ol>
          <p>
            The sequence is retried up to <strong>3 times</strong>; the whole process can take up to <strong>about one hour</strong>.
            It is <strong>best effort</strong>: AKS does not guarantee a node is restored in every scenario, and these numbers are
            documented behaviour, not an SLA. Plan your SLOs accordingly.
          </p>
        </Section>

        <Section id="events" title="Which events show it happening?">
          <p>
            Kubernetes events with source <Code>aks-auto-repair</Code> appear on the node object:
          </p>
          <ul className="grid grid-cols-1 gap-1 font-mono text-xs sm:grid-cols-3">
            {["Reboot", "Reimage", "Redeploy"].map((a) => (
              <li key={a}>
                Node{a}Start
                <br />
                Node{a}End
                <br />
                Node{a}Error
              </li>
            ))}
          </ul>
          <p>
            “End” events mean the action completed – they do not state whether the node is healthy afterwards. This dashboard
            highlights <em>only</em> events whose reporting component is <Code>aks-auto-repair</Code>; simulated events are
            labelled SIMULATED and pod deletes, drains or VM shutdowns are never presented as proof of native auto-repair.
          </p>
        </Section>

        <Section id="exceptions" title="When might auto-repair not happen?">
          <ul className="list-disc space-y-1 pl-5">
            <li>
              The node has the taint <Code>node.cloudprovider.kubernetes.io/shutdown</Code> or{" "}
              <Code>ToBeDeletedByClusterAutoscaler</Code>.
            </li>
            <li>
              The node is being upgraded and carries the scale-down-disabled annotations (
              <Code>cluster-autoscaler.kubernetes.io/scale-down-disabled: "true"</Code> and{" "}
              <Code>kubernetes.azure.com/azure-cluster-autoscaler-scale-down-disabled-reason: "upgrade"</Code>).
            </li>
            <li>A network configuration error prevents the node from reporting status.</li>
            <li>The node never registered as a healthy node.</li>
          </ul>
          <p>If a node remains unhealthy, investigate manually.</p>
        </Section>

        <Section id="compare" title="How is it different from other mechanisms?">
          <dl className="space-y-2">
            <div>
              <dt className="font-semibold">Cluster autoscaler</dt>
              <dd className="text-muted">
                Adds or removes nodes based on pending pods and utilisation. It does not repair an unhealthy node.
              </dd>
            </div>
            <div>
              <dt className="font-semibold">Pod self-healing</dt>
              <dd className="text-muted">
                Kubernetes restarts failed containers and reschedules pods of a lost node (after eviction timeouts). It does not
                fix the node itself and a single replica still has downtime.
              </dd>
            </div>
            <div>
              <dt className="font-semibold">Azure VM platform recovery</dt>
              <dd className="text-muted">
                The VM platform handles infrastructure maintenance and host failures of the VM. AKS auto-repair works at the
                Kubernetes node-health level; the two cooperate.
              </dd>
            </div>
          </dl>
        </Section>

        <Section id="resiliency" title="Why is app-level resiliency still required?">
          <p>
            Repair takes minutes, not seconds, and is best effort. Workloads must tolerate a node disappearing: run multiple
            replicas, spread them across zones and nodes (topology spread constraints), define readiness/liveness/startup
            probes and graceful shutdown. PodDisruptionBudgets protect against <em>voluntary</em> disruptions (drains, upgrades)
            only – they do not prevent downtime during involuntary node failures.
          </p>
        </Section>

        <Section id="escalate" title="When should you escalate to Microsoft Support?">
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Repeated <Code>NodeRebootError</Code>, <Code>NodeReimageError</Code> or <Code>NodeRedeployError</Code> events.
            </li>
            <li>A node stays NotReady after the documented sequence has run (including retries).</li>
            <li>Repeated unhealthy nodes in the same pool or zone, or no repair when none of the exclusions above apply.</li>
          </ul>
        </Section>

        <Section id="preview" title="Configuring repair actions (remediator-config)">
          <Notice tone="warn" testId="preview-notice">
            <strong>PREVIEW</strong> – provided “as is”, excluded from SLAs and not meant for production use.
          </Notice>
          <p>
            Behaviour for NotReady nodes can be changed via JSON in <Code>data.appConfig</Code> of the{" "}
            <Code>remediator-config</Code> ConfigMap in <Code>kube-system</Code> (<Code>cluster.nodeNotReady.repair</Code>).
            Detection thresholds and retry counts are not changed. If you configure any action, every omitted action becomes
            false.
          </p>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              <Code>cordonAndDrain</Code> – cordon and drain before VM repair (default false)
            </li>
            <li>
              <Code>reboot</Code>, <Code>reimage</Code>, <Code>redeploy</Code> – default true
            </li>
            <li>
              <Code>deallocate</Code> – deallocate and re-allocate the VM (default false)
            </li>
            <li>
              <Code>delete</Code> – delete the node (VMSS only), with <Code>deleteOptions.scaleUp</Code> and{" "}
              <Code>deleteOptions.deleteIfScaleUpFailed</Code>
            </li>
          </ul>
          <p className="text-muted">At least one VM repair action must be selected. Repair actions can interrupt workloads and destroy node-local data.</p>
        </Section>

        <Section id="links" title="Official documentation">
          <ul className="space-y-1">
            {LEARN_LINKS.map((l) => (
              <li key={l.id}>
                <a
                  href={l.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid={`learn-link-${l.id}`}
                  className="text-azure-700 underline hover:text-azure-900 dark:text-azure-300 dark:hover:text-azure-100"
                >
                  {l.label}
                  <span className="sr-only"> (opens in a new tab)</span>
                </a>
              </li>
            ))}
          </ul>
        </Section>
      </div>
    </>
  );
}
