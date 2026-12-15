"""Safety checks. ALL must pass before an experiment can start."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from .config import SCENARIO_NAMESPACE, SCENARIOS, RunnerSettings
from .kube import KubeOps, NodeInfo

PROVIDER_ID_RE = re.compile(
    r"^azure:///subscriptions/(?P<sub>[^/]+)/resourceGroups/(?P<rg>[^/]+)/providers/", re.IGNORECASE
)
NODE_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
TOOLS_NAMESPACE = "aks-demo-tools"
VMSS_WARNING = (
    "Shutting a VM down adds the node.cloudprovider.kubernetes.io/shutdown taint, and AKS documents that nodes with this "
    "taint are not repaired by node auto-repair. This scenario is therefore LIKELY EXCLUDED from native auto-repair; "
    "do not use it as proof of auto-repair."
)
VMSS_COMMAND_REFERENCE = (
    "Execution is delegated to the chaos/ scripts (Azure Chaos Studio 'Virtual Machine Scale Set Shutdown' fault). "
    "Manual reference (not executed by the runner): az vmss stop --resource-group <MC_resource_group> --name <vmss> "
    "--instance-ids <id>  (use 'az vmss start' to restore)."
)


@dataclass
class Check:
    id: str
    label: str
    ok: bool
    detail: str
    level: str = "pass"  # pass | warning | fail

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _check(cid: str, label: str, ok: bool, detail: str) -> Check:
    return Check(cid, label, ok, detail, "pass" if ok else "fail")


def parse_provider_id(provider_id: str) -> tuple[str, str] | None:
    match = PROVIDER_ID_RE.match(provider_id or "")
    return (match.group("sub"), match.group("rg")) if match else None


def normalize_target(target: Any) -> tuple[str | None, str]:
    """Returns (single node name or None, detail)."""
    if isinstance(target, (list, tuple, set)):
        if len(target) != 1:
            return None, f"exactly one target node is allowed, got {len(target)}"
        target = next(iter(target))
    if not isinstance(target, str) or not NODE_NAME_RE.match(target.strip()):
        return None, "target must be a single Kubernetes node name (no lists, wildcards or separators)"
    return target.strip(), "single node name"


def confirmation_phrase(settings: RunnerSettings, node: str) -> str:
    return f"I CONFIRM {settings.cluster_name} {node}"


def run_checks(
    kube: KubeOps, settings: RunnerSettings, scenario: str, target: Any, experiment_running: bool, target_scenario: str = "a"
) -> list[Check]:
    checks: list[Check] = []
    checks.append(_check("scenario_supported", "Scenario is supported", scenario in SCENARIOS,
                         scenario if scenario in SCENARIOS else f"unknown scenario '{scenario}'; supported: {', '.join(SCENARIOS)}"))
    if scenario == "node_kubelet_stop":
        checks.append(_check("kubelet_fault_enabled", "Experimental kubelet fault explicitly enabled",
                             settings.enable_kubelet_fault, "ENABLE_EXPERIMENTAL_KUBELET_FAULT=true"
                             if settings.enable_kubelet_fault else "set ENABLE_EXPERIMENTAL_KUBELET_FAULT=true to allow"))
        checks.append(Check("experimental_warning", "EXPERIMENTAL fault", True,
                            "Stops the kubelet on the target node (real NotReady). Only candidate that may trigger native "
                            "auto-repair; a host-level restore timer is scheduled as a safety net.", "warning"))
    if scenario == "chaos_vmss_shutdown":
        checks.append(Check("shutdown_taint_exclusion", "VM shutdown likely excluded from native auto-repair", True,
                            VMSS_WARNING, "warning"))
    checks.append(_check("no_other_experiment", "No other experiment is running", not experiment_running,
                         "idle" if not experiment_running else "another experiment is running"))
    node_name, detail = normalize_target(target)
    checks.append(_check("single_target", "Exactly one target node", node_name is not None, detail))

    try:
        nodes = kube.list_nodes()
    except Exception as exc:
        checks.append(_check("cluster_reachable", "Kubernetes API reachable", False, f"cannot list nodes: {str(exc)[:150]}"))
        return checks

    node: NodeInfo | None = next((n for n in nodes if n.name == node_name), None) if node_name else None
    checks.append(_check("target_exists", "Target node exists in the cluster", node is not None,
                         f"found {node_name}" if node else f"node '{node_name}' not found"))

    context = kube.context_cluster()
    context_ok = context is None or context == settings.cluster_name
    checks.append(_check("cluster_context", "Kube context points at the expected cluster", context_ok,
                         "in-cluster identity" if context is None else f"context cluster '{context}', expected '{settings.cluster_name}'"))

    parsed = parse_provider_id(node.provider_id) if node else None
    rg_ok = bool(parsed and parsed[1].lower().startswith(settings.expected_mc_prefix))
    checks.append(_check("node_cluster_membership", "Node belongs to the expected cluster (MC_ resource group)", rg_ok,
                         f"providerID resource group '{parsed[1]}'" if parsed else "node providerID missing or not an Azure providerID")
                  if node else _check("node_cluster_membership", "Node belongs to the expected cluster (MC_ resource group)", False, "no target node"))
    sub_ok = bool(parsed and settings.expected_subscription_id and parsed[0].lower() == settings.expected_subscription_id.lower())
    sub_detail = ("EXPECTED_SUBSCRIPTION_ID is not configured" if not settings.expected_subscription_id
                  else ("subscription id matches" if sub_ok else "node subscription id differs from EXPECTED_SUBSCRIPTION_ID"))
    checks.append(_check("subscription", "Subscription matches the expected subscription", sub_ok, sub_detail))

    ready_nodes = [n for n in nodes if n.ready]
    checks.append(_check("min_ready_nodes", "At least 3 Ready nodes before start", len(ready_nodes) >= 3,
                         f"{len(ready_nodes)} Ready of {len(nodes)} nodes"))
    if node:
        healthy = bool(node.ready) and not node.unschedulable
        checks.append(_check("target_ready_schedulable", "Target node is Ready and not cordoned", healthy,
                             f"ready={node.ready}, unschedulable={node.unschedulable}"))
        tools = [p.name for p in kube.list_pods(TOOLS_NAMESPACE, node=node.name) if not p.terminating]
        checks.append(_check("no_tool_pods_on_target", "Target node hosts no aks-demo-tools pods (dashboard/loadgen)", not tools,
                             "none" if not tools else f"tool pods on target: {', '.join(tools)}"))
    else:
        checks.append(_check("target_ready_schedulable", "Target node is Ready and not cordoned", False, "no target node"))
        checks.append(_check("no_tool_pods_on_target", "Target node hosts no aks-demo-tools pods", False, "no target node"))

    deploy = kube.get_deployment(SCENARIO_NAMESPACE["b"], "demo-app")
    b_ok = deploy is not None and deploy.desired > 0 and deploy.available == deploy.desired
    checks.append(_check("scenario_b_healthy", "Scenario B available replicas == desired", b_ok,
                         "scenario B deployment not found" if deploy is None else f"available {deploy.available} / desired {deploy.desired}"))
    pdbs = kube.get_pdbs(SCENARIO_NAMESPACE["b"])
    pdb_ok = bool(pdbs) and all(p.disruptions_allowed >= 1 for p in pdbs)
    checks.append(_check("pdb_allows", "Scenario B PodDisruptionBudget allows a disruption", pdb_ok,
                         "no PDB found in aks-demo-b" if not pdbs else ", ".join(f"{p.name}: allowed={p.disruptions_allowed}" for p in pdbs)))
    if scenario == "pod_failure" and target_scenario not in SCENARIO_NAMESPACE:
        checks.append(_check("target_scenario", "Target scenario namespace is a or b", False, f"'{target_scenario}'"))
    return checks


def all_ok(checks: list[Check]) -> bool:
    return all(c.ok for c in checks)
