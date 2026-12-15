import type { LifecycleStage, LifecycleStageId } from "../types";

export const LIFECYCLE_NOTICE =
  "Documented default lifecycle – not every stage always occurs; best effort, not an SLA";

export interface StageDoc {
  id: LifecycleStageId;
  label: string;
  summary: string;
  detail: string;
}

/** Documented stages (Microsoft Learn: node auto-repair). Timings are documented defaults, not guarantees. */
export const STAGE_DOCS: StageDoc[] = [
  {
    id: "healthy",
    label: "Healthy",
    summary: "Node reports Ready to the Kubernetes control plane.",
    detail:
      "The kubelet posts regular status updates and the node condition Ready is True. AKS node auto-repair only acts on nodes it considers unhealthy.",
  },
  {
    id: "unhealthy",
    label: "Unhealthy",
    summary: "Node becomes NotReady or stops reporting status.",
    detail:
      "AKS documents a node as unhealthy when it reports NotReady on consecutive checks within a 10-minute window, or when it reports no status at all for 10 minutes.",
  },
  {
    id: "detected",
    label: "Detected",
    summary: "AKS detects the unhealthy condition.",
    detail:
      "AKS monitors node status and identifies the node as a repair candidate. Detection is not instantaneous and is not something this dashboard can time precisely.",
  },
  {
    id: "detection_period",
    label: "Detection / wait period",
    summary: "AKS waits to see if the node self-recovers (documented: unhealthy ≥ 5 minutes).",
    detail:
      "Documentation states that if a node stays unhealthy for at least 5 minutes, AKS starts remediation. Transient problems that clear within the window do not trigger repair. Do not treat this value as a guarantee.",
  },
  {
    id: "reboot",
    label: "Reboot",
    summary: "First remediation action: reboot the node.",
    detail:
      "AKS reboots the node first. Observable as aks-auto-repair events NodeRebootStart / NodeRebootEnd (or NodeRebootError) performed by the aks-remediator user.",
  },
  {
    id: "reimage",
    label: "Reimage",
    summary: "If still unhealthy after reboot: reimage the node.",
    detail:
      "If the node remains unhealthy after the reboot, AKS reimages it. Events: NodeReimageStart / NodeReimageEnd / NodeReimageError. Local ephemeral data on the node is lost.",
  },
  {
    id: "redeploy",
    label: "Redeploy (Linux)",
    summary: "If still unhealthy after reimage: redeploy the node (Linux).",
    detail:
      "For Linux nodes, AKS redeploys the node as the last action. Events: NodeRedeployStart / NodeRedeployEnd / NodeRedeployError.",
  },
  {
    id: "retry",
    label: "Retry",
    summary: "The sequence is retried up to 3 times.",
    detail:
      "The documented reboot → reimage → redeploy sequence is retried up to 3 times. The whole process can take up to about an hour. This is best effort and not a service-level agreement.",
  },
  {
    id: "recovered_or_manual",
    label: "Recovered or manual action",
    summary: "Node returns to Ready, or manual intervention / Microsoft Support is needed.",
    detail:
      "If the node becomes Ready again it is considered recovered. If repair is exhausted or skipped (for example shutdown taint, upgrade annotations, network issues, node never registered) investigate manually and escalate to Microsoft Support when needed.",
  },
];

export function mergeStages(backend: LifecycleStage[] | undefined): Array<StageDoc & { stage: LifecycleStage | null }> {
  return STAGE_DOCS.map((doc) => ({
    ...doc,
    stage: backend?.find((s) => s.id === doc.id) ?? null,
  }));
}
