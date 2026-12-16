#!/usr/bin/env python3
"""Offline sanity checks for the Kubernetes manifests (no cluster needed).

Renders each kustomization with `kubectl kustomize` (client-side only) when kubectl is available, otherwise
loads the raw YAML files, then asserts the resiliency / security properties documented in README.md.

Usage:  python kubernetes/validate.py        (exit code 0 = all checks passed)
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
PART_OF = "aks-node-auto-repair-demo"
errors: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    if not cond:
        errors.append(msg)


def render(path: Path) -> list[dict]:
    if shutil.which("kubectl"):
        res = subprocess.run(["kubectl", "kustomize", str(path)], capture_output=True, text=True)
        if res.returncode == 0:
            return [d for d in yaml.safe_load_all(res.stdout) if d]
        errors.append(f"kubectl kustomize {path} failed: {res.stderr.strip()}")
        return []
    docs: list[dict] = []
    for f in sorted(path.rglob("*.yaml")):
        if f.name == "kustomization.yaml":
            continue
        docs.extend(d for d in yaml.safe_load_all(f.read_text(encoding="utf-8")) if d)
    return docs


def check_kustomization_files() -> None:
    for k in ROOT.rglob("kustomization.yaml"):
        data = yaml.safe_load(k.read_text(encoding="utf-8"))
        for res in data.get("resources", []):
            check((k.parent / res).exists(), f"{k.relative_to(ROOT)}: resource '{res}' does not exist")
        yaml_files = {f.name for f in k.parent.glob("*.yaml") if f.name != "kustomization.yaml"}
        listed = {Path(r).name for r in data.get("resources", [])}
        for orphan in yaml_files - listed:
            check(False, f"{k.relative_to(ROOT)}: {orphan} is not listed in resources")


def by_kind(docs, kind):
    return [d for d in docs if d.get("kind") == kind]


def find(docs, kind, name, ns=None):
    for d in by_kind(docs, kind):
        m = d["metadata"]
        if m["name"] == name and (ns is None or m.get("namespace") == ns):
            return d
    return None


def pod_spec(dep):
    return dep["spec"]["template"]["spec"]


def check_container_security(dep, label):
    ps = pod_spec(dep)
    psc = ps.get("securityContext", {})
    check(psc.get("runAsNonRoot") is True, f"{label}: pod securityContext.runAsNonRoot must be true")
    check(psc.get("seccompProfile", {}).get("type") == "RuntimeDefault", f"{label}: seccompProfile RuntimeDefault required")
    check("automountServiceAccountToken" in ps, f"{label}: automountServiceAccountToken must be set explicitly")
    for c in ps["containers"]:
        sc = c.get("securityContext", {})
        n = f"{label}/{c['name']}"
        check(sc.get("allowPrivilegeEscalation") is False, f"{n}: allowPrivilegeEscalation must be false")
        check(sc.get("readOnlyRootFilesystem") is True, f"{n}: readOnlyRootFilesystem must be true")
        check(sc.get("capabilities", {}).get("drop") == ["ALL"], f"{n}: capabilities.drop must be [ALL]")
        check(not sc.get("privileged"), f"{n}: must not be privileged")
        res = c.get("resources", {})
        for part in ("requests", "limits"):
            for r in ("cpu", "memory"):
                check(r in res.get(part, {}), f"{n}: resources.{part}.{r} missing")
        check("__ACR__/" in c["image"] and "__TAG__" in c["image"], f"{n}: image must use __ACR__/..:__TAG__ placeholders")
        check(c.get("readinessProbe") is not None, f"{n}: readinessProbe missing")
        check(c.get("livenessProbe") is not None, f"{n}: livenessProbe missing")


def check_workloads() -> None:
    docs = render(ROOT / "workloads")
    a = find(docs, "Deployment", "demo-app", "aks-demo-a")
    b = find(docs, "Deployment", "demo-app", "aks-demo-b")
    check(a is not None and b is not None, "workloads: demo-app Deployments missing in aks-demo-a/aks-demo-b")
    if not (a and b):
        return
    # Scenario A: intentionally basic
    check(a["spec"]["replicas"] == 1, "scenario A: replicas must be 1")
    check(not pod_spec(a).get("topologySpreadConstraints"), "scenario A: must not define topologySpreadConstraints")
    check(find(docs, "PodDisruptionBudget", "demo-app", "aks-demo-a") is None, "scenario A: must not have a PDB")
    check(a["spec"]["template"]["metadata"]["labels"].get("scenario") == "a", "scenario A: pod label scenario=a")
    check_container_security(a, "scenario-a")

    # Scenario B: resilient
    check_container_security(b, "scenario-b")
    check(b["spec"]["replicas"] == 3, "scenario B: replicas must be 3")
    ru = b["spec"]["strategy"]["rollingUpdate"]
    check(ru.get("maxUnavailable") == 0 and ru.get("maxSurge") == 1, "scenario B: RollingUpdate maxUnavailable 0 / maxSurge 1")
    ps = pod_spec(b)
    check(ps.get("terminationGracePeriodSeconds", 0) >= 15, "scenario B: terminationGracePeriodSeconds missing/too small")
    c = ps["containers"][0]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        check(probe in c, f"scenario B: {probe} missing")
    check("preStop" in c.get("lifecycle", {}), "scenario B: lifecycle.preStop missing")
    spread = {t["topologyKey"]: t for t in ps.get("topologySpreadConstraints", [])}
    check("topology.kubernetes.io/zone" in spread, "scenario B: zone topologySpreadConstraint missing")
    check("kubernetes.io/hostname" in spread, "scenario B: hostname topologySpreadConstraint missing")
    if "kubernetes.io/hostname" in spread:
        check(spread["kubernetes.io/hostname"]["whenUnsatisfiable"] == "DoNotSchedule", "scenario B: hostname spread must be DoNotSchedule")
    if "topology.kubernetes.io/zone" in spread:
        check(spread["topology.kubernetes.io/zone"]["whenUnsatisfiable"] == "ScheduleAnyway", "scenario B: zone spread must be ScheduleAnyway")
    for t in spread.values():
        check(t.get("labelSelector", {}).get("matchLabels", {}).get("app") == "demo-app", "scenario B: spread labelSelector must select app=demo-app")
    check(ps.get("affinity", {}).get("podAntiAffinity", {}).get("preferredDuringSchedulingIgnoredDuringExecution"),
          "scenario B: preferred podAntiAffinity missing")
    tol = {t["key"]: t for t in ps.get("tolerations", [])}
    for key in ("node.kubernetes.io/not-ready", "node.kubernetes.io/unreachable"):
        t = tol.get(key)
        check(t is not None and t.get("effect") == "NoExecute" and isinstance(t.get("tolerationSeconds"), int)
              and t["tolerationSeconds"] <= 60, f"scenario B: explicit short tolerationSeconds for {key} missing")
    pdb = find(docs, "PodDisruptionBudget", "demo-app", "aks-demo-b")
    check(pdb is not None, "scenario B: PodDisruptionBudget missing")
    if pdb:
        check(pdb["spec"].get("minAvailable") == 2, "scenario B: PDB minAvailable must be 2")
        sel = pdb["spec"]["selector"]["matchLabels"]
        tpl = b["spec"]["template"]["metadata"]["labels"]
        check(all(tpl.get(k) == v for k, v in sel.items()), "scenario B: PDB selector does not match pod labels")
    for dep, ns in ((a, "aks-demo-a"), (b, "aks-demo-b")):
        svc = find(docs, "Service", "demo-app", ns)
        check(svc is not None, f"{ns}: Service demo-app missing")
        if svc:
            check(svc["spec"]["ports"][0]["port"] == 80, f"{ns}: Service port must be 80")
            check(all(dep["spec"]["template"]["metadata"]["labels"].get(k) == v for k, v in svc["spec"]["selector"].items()),
                  f"{ns}: Service selector does not match pods")
            check(svc["spec"].get("type", "ClusterIP") == "ClusterIP", f"{ns}: Service must be ClusterIP")


def check_base() -> None:
    docs = render(ROOT)
    # namespaces / PSA
    ns = {d["metadata"]["name"]: d["metadata"].get("labels", {}) for d in by_kind(docs, "Namespace")}
    for name in ("aks-demo-a", "aks-demo-b", "aks-demo-tools", "aks-demo-chaos"):
        check(name in ns, f"namespace {name} missing")
    for name, labels in ns.items():
        level = labels.get("pod-security.kubernetes.io/enforce")
        if name == "aks-demo-chaos":
            check(level == "privileged", "aks-demo-chaos must be the privileged namespace")
        else:
            check(level in ("restricted", "baseline"), f"{name}: PSA enforce must be restricted/baseline, got {level}")
    # tools
    sas = {d["metadata"]["name"]: d for d in by_kind(docs, "ServiceAccount")}
    for name, dep_name, port in (("loadgen", "loadgen", 8080), ("dashboard-api", "dashboard-api", 8000),
                                 ("dashboard-web", "dashboard-web", 8080), ("experiment-runner", "experiment-runner", 8001)):
        dep = find(docs, "Deployment", dep_name, "aks-demo-tools")
        check(dep is not None, f"tools: Deployment {dep_name} missing")
        if not dep:
            continue
        check_container_security(dep, dep_name)
        check(pod_spec(dep).get("serviceAccountName") in sas, f"{dep_name}: ServiceAccount missing")
        check(pod_spec(dep).get("affinity", {}).get("podAntiAffinity", {}).get("preferredDuringSchedulingIgnoredDuringExecution"),
              f"{dep_name}: preferred podAntiAffinity missing")
        svc = find(docs, "Service", dep_name, "aks-demo-tools")
        check(svc is not None and svc["spec"]["ports"][0]["port"] == port, f"{dep_name}: Service on port {port} missing")
        check(svc is None or svc["spec"].get("type", "ClusterIP") == "ClusterIP", f"{dep_name}: Service must be ClusterIP")
    for name in ("loadgen", "dashboard-web"):
        check(sas[name].get("automountServiceAccountToken") is False, f"{name}: SA token must not be mounted")
    # the token Secret is never committed
    check(not by_kind(docs, "Secret"), "no Secret objects may be committed")
    # RBAC
    for kind in ("Role", "ClusterRole"):
        for r in by_kind(docs, kind):
            for rule in r.get("rules", []):
                n = f"{kind}/{r['metadata']['name']}"
                check("secrets" not in rule.get("resources", []), f"{n}: grants access to secrets")
                check("*" not in rule.get("resources", []) and "*" not in rule.get("verbs", []) and "*" not in rule.get("apiGroups", []),
                      f"{n}: wildcard rule")
    ro = find(docs, "ClusterRole", "aks-demo-dashboard-api-readonly")
    check(ro is not None, "dashboard-api ClusterRole missing")
    if ro:
        verbs = {v for rule in ro["rules"] for v in rule["verbs"]}
        check(verbs <= {"get", "list", "watch"}, f"dashboard-api ClusterRole must be read-only, has {verbs}")
    nodes_role = find(docs, "ClusterRole", "aks-demo-experiment-runner-nodes")
    check(nodes_role is not None and all(
              rule["resources"] == ["nodes"] or (rule["resources"] == ["events"] and set(rule["verbs"]) <= {"get", "list", "watch"})
              for rule in nodes_role["rules"]),
          "runner ClusterRole must only cover nodes (+ read-only events)")
    for b in by_kind(docs, "ClusterRoleBinding") + by_kind(docs, "RoleBinding"):
        for s in b["subjects"]:
            check(s["name"] not in ("loadgen", "dashboard-web"), f"{b['metadata']['name']}: loadgen/dashboard-web must have no bindings")
            check(not (s["name"] == "dashboard-api" and "runner" in b["roleRef"]["name"]), "dashboard-api must not be bound to runner roles")
            check(not (s["name"] == "experiment-runner" and "readonly" in b["roleRef"]["name"]), "runner uses its own roles")
    rr = [r for r in by_kind(docs, "Role") if r["metadata"]["name"] == "aks-demo-experiment-runner"]
    check({r["metadata"]["namespace"] for r in rr} == {"aks-demo-a", "aks-demo-b", "aks-demo-tools", "aks-demo-chaos"},
          "runner Roles expected in a, b, tools, chaos")
    for r in rr:
        if r["metadata"]["namespace"] == "aks-demo-tools":
            for rule in r["rules"]:
                if set(rule["verbs"]) & {"update", "patch", "delete", "create"}:
                    check(rule.get("resourceNames") == ["loadgen"], "tools Role: writes must be limited to deployment loadgen")
    # common labels
    for d in docs:
        check(d["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") == PART_OF,
              f"{d['kind']}/{d['metadata']['name']}: missing part-of label")


def check_netpol() -> None:
    docs = render(ROOT / "network-policies")
    names = {d["metadata"]["name"] for d in by_kind(docs, "NetworkPolicy")}
    for n in ("default-deny-all", "allow-dns-egress", "dashboard-web", "dashboard-api", "experiment-runner", "loadgen", "allow-loadgen-ingress"):
        check(n in names, f"NetworkPolicy {n} missing")
    base = {d["metadata"]["name"] for d in render(ROOT) if d["kind"] == "NetworkPolicy"}
    check(not base, "NetworkPolicies must stay out of the base kustomization (optional)")
    check(bool(render(ROOT / "optional-network-policies")), "optional-network-policies kustomization does not render")


def main() -> int:
    check_kustomization_files()
    check_workloads()
    check_base()
    check_netpol()
    if errors:
        print(f"FAILED ({len(errors)} problem(s), {checks} checks):")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"OK - {checks} checks passed (kubectl kustomize used: {bool(shutil.which('kubectl'))})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
