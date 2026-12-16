"""Static security checks of the Kubernetes manifests, Dockerfiles and Helm chart (no cluster needed)."""
from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import PY, ROOT

K8S = ROOT / "kubernetes"
READ_ONLY_VERBS = {"get", "list", "watch"}
DEMO_NAMESPACES = {"aks-demo-a", "aks-demo-b", "aks-demo-tools", "aks-demo-chaos"}


def load_docs(*dirs: Path) -> list[dict[str, Any]]:
    docs = []
    for base in dirs:
        for path in sorted(base.rglob("*.yaml")):
            if "templates" in path.parts:
                continue
            for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
                if isinstance(doc, dict) and doc.get("kind") and doc["kind"] != "Kustomization":
                    doc["_file"] = path.relative_to(ROOT).as_posix()
                    docs.append(doc)
    return docs


@pytest.fixture(scope="module")
def docs() -> list[dict[str, Any]]:
    found = load_docs(K8S)
    assert len(found) > 20
    return found


def of_kind(docs: list[dict[str, Any]], *kinds: str) -> list[dict[str, Any]]:
    return [d for d in docs if d["kind"] in kinds]


def rules_for_sa(docs: list[dict[str, Any]], sa: str, namespace: str = "aks-demo-tools") -> list[tuple[str, str, dict[str, Any]]]:
    """Returns (scope, role-name, rule) for every rule effectively granted to the ServiceAccount."""
    roles = {(d["kind"], d["metadata"].get("namespace", ""), d["metadata"]["name"]): d for d in of_kind(docs, "Role", "ClusterRole")}
    granted = []
    for b in of_kind(docs, "RoleBinding", "ClusterRoleBinding"):
        if not any(s.get("kind") == "ServiceAccount" and s["name"] == sa and s.get("namespace", b["metadata"].get("namespace")) == namespace
                   for s in b.get("subjects", [])):
            continue
        ref = b["roleRef"]
        ns = b["metadata"].get("namespace", "") if ref["kind"] == "Role" else ""
        role = roles[(ref["kind"], ns, ref["name"])]
        scope = ns or "cluster"
        granted += [(scope, ref["name"], rule) for rule in role.get("rules", [])]
    return granted


def bindings_for_sa(docs: list[dict[str, Any]], sa: str) -> list[str]:
    return [
        f'{b["kind"]}/{b["metadata"]["name"]}' for b in of_kind(docs, "RoleBinding", "ClusterRoleBinding")
        if any(s.get("name") == sa for s in b.get("subjects", []))
    ]


def pod_specs(docs: list[dict[str, Any]]):
    for d in of_kind(docs, "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"):
        spec = d["spec"]["template"]["spec"] if d["kind"] != "CronJob" else d["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        yield d, spec


# ---------------------------------------------------------------------------------------------- RBAC
def test_dashboard_api_is_strictly_read_only(docs):
    granted = rules_for_sa(docs, "dashboard-api")
    assert granted, "dashboard-api has no permissions at all?"
    for scope, role, rule in granted:
        where = f"{scope}/{role}: {rule}"
        assert set(rule["verbs"]) <= READ_ONLY_VERBS, f"write verb for dashboard-api in {where}"
        assert "*" not in rule["verbs"] and "*" not in rule.get("resources", []) and "*" not in rule.get("apiGroups", []), where
        assert "secrets" not in rule.get("resources", []), where
        assert not any("/" in r and r.split("/")[1] in {"exec", "attach", "portforward", "proxy", "eviction", "binding", "status"}
                       for r in rule.get("resources", [])), where
        assert not {"escalate", "bind", "impersonate"} & set(rule["verbs"]), where
    cluster_wide = [r for scope, _, r in granted if scope == "cluster"]
    assert cluster_wide and all(set(r["verbs"]) <= READ_ONLY_VERBS for r in cluster_wide)


def test_dashboard_api_reads_only_the_documented_resources(docs):
    allowed = {"nodes", "pods", "events", "namespaces", "deployments", "replicasets", "poddisruptionbudgets", "configmaps"}
    seen = {res for _, _, rule in rules_for_sa(docs, "dashboard-api") for res in rule["resources"]}
    assert seen <= allowed | {"nodes", "pods"}, f"unexpected resources: {seen - allowed}"


def test_dashboard_api_configmap_access_is_one_named_object_in_kube_system(docs):
    cm = [(s, r, rule) for s, r, rule in rules_for_sa(docs, "dashboard-api") if "configmaps" in rule["resources"]]
    assert len(cm) == 1
    scope, _, rule = cm[0]
    assert scope == "kube-system" and rule["resourceNames"] == ["remediator-config"] and rule["verbs"] == ["get"]


def test_loadgen_and_dashboard_web_have_no_rbac_and_no_token_mount(docs):
    for sa in ("loadgen", "dashboard-web"):
        assert bindings_for_sa(docs, sa) == [], f"{sa} must not be bound to any Role/ClusterRole"
        sa_doc = next(d for d in of_kind(docs, "ServiceAccount") if d["metadata"]["name"] == sa)
        assert sa_doc.get("automountServiceAccountToken") is False
        dep = next(d for d in of_kind(docs, "Deployment") if d["metadata"]["name"] == sa)
        assert dep["spec"]["template"]["spec"]["automountServiceAccountToken"] is False
        assert dep["spec"]["template"]["spec"]["serviceAccountName"] == sa


def test_experiment_runner_roles_never_touch_secrets_or_use_wildcards(docs):
    granted = rules_for_sa(docs, "experiment-runner")
    assert granted
    for scope, role, rule in granted:
        where = f"{scope}/{role}: {rule}"
        assert "secrets" not in rule.get("resources", []), where
        for key in ("verbs", "resources", "apiGroups"):
            assert "*" not in rule.get(key, []), where
        assert not {"escalate", "bind", "impersonate", "deletecollection"} & set(rule["verbs"]), where
        assert not any(r.endswith(("/exec", "/attach", "/portforward", "/proxy")) for r in rule.get("resources", [])), where


def test_experiment_runner_scope_is_narrow(docs):
    granted = rules_for_sa(docs, "experiment-runner")
    cluster = [rule for scope, _, rule in granted if scope == "cluster"]
    assert cluster and all(rule["resources"] in (["nodes"], ["events"]) for rule in cluster), "only nodes (+ read-only events) may be cluster-scoped"
    assert all(set(rule["verbs"]) <= {"get", "list", "watch"} for rule in cluster if rule["resources"] == ["events"])
    assert {v for rule in cluster if rule["resources"] == ["nodes"] for v in rule["verbs"]} == {"get", "list", "watch", "patch"}
    scopes = {scope for scope, _, _ in granted if scope != "cluster"}
    assert scopes == DEMO_NAMESPACES, scopes  # nothing in kube-system or any other namespace
    for scope, _, rule in granted:
        if scope == "aks-demo-tools" and set(rule["verbs"]) - READ_ONLY_VERBS:
            assert rule.get("resourceNames") == ["loadgen"], "tools writes are limited to the loadgen deployment"
        if scope == "aks-demo-chaos":
            assert rule["resources"] in (["pods"], ["pods/log"])
        if "pods" in rule["resources"] and "delete" in rule["verbs"]:
            assert scope in {"aks-demo-a", "aks-demo-b", "aks-demo-chaos"}, f"pod delete outside demo namespaces: {scope}"


def test_nobody_is_bound_to_a_powerful_builtin_role_and_no_other_identity_is_granted_rights(docs):
    for b in of_kind(docs, "RoleBinding", "ClusterRoleBinding"):
        assert b["roleRef"]["name"] not in {"cluster-admin", "admin", "edit", "system:masters"}, b["metadata"]["name"]
        for s in b["subjects"]:
            assert s["kind"] == "ServiceAccount" and s["name"] in {"dashboard-api", "experiment-runner"}, s
    for d in of_kind(docs, "Role", "ClusterRole"):
        for rule in d.get("rules", []):
            assert "secrets" not in rule.get("resources", []), d["metadata"]["name"]
            assert "*" not in rule.get("verbs", []) and "*" not in rule.get("resources", []), d["metadata"]["name"]


def test_no_secret_objects_in_repo_manifests(docs):
    assert of_kind(docs, "Secret") == [], "Secrets must be generated at deploy time, never committed"
    helm = ROOT / "helm"
    for path in helm.rglob("*.yaml"):
        assert not re.search(r"(?m)^kind:\s*Secret\b", path.read_text(encoding="utf-8")), path


# ---------------------------------------------------------------------------------------------- namespaces / PSA
def test_pod_security_labels(docs):
    namespaces = {d["metadata"]["name"]: d["metadata"].get("labels", {}) for d in of_kind(docs, "Namespace")}
    assert set(namespaces) == DEMO_NAMESPACES
    for name, labels in namespaces.items():
        expected = "privileged" if name == "aks-demo-chaos" else "restricted"
        for mode in ("enforce", "audit", "warn"):
            assert labels.get(f"pod-security.kubernetes.io/{mode}") == expected, f"{name} {mode}"
    privileged = [n for n, labels in namespaces.items() if "privileged" in labels.values()]
    assert privileged == ["aks-demo-chaos"]
    quota = [d for d in of_kind(docs, "ResourceQuota") if d["metadata"]["namespace"] == "aks-demo-chaos"]
    assert quota and int(quota[0]["spec"]["hard"]["pods"]) <= 5


def test_runner_privileged_pods_are_only_created_in_the_chaos_namespace():
    engine = (ROOT / "backend" / "runner" / "engine.py").read_text(encoding="utf-8")
    assert engine.count('"privileged": True') == 1
    creates = re.findall(r"create_pod\(([^)]*)\)", engine)
    assert creates and all("CHAOS_NAMESPACE" in c for c in creates), creates
    assert '"namespace": CHAOS_NAMESPACE' in engine


# ---------------------------------------------------------------------------------------------- workloads
def test_every_pod_runs_non_root_drops_all_capabilities_and_is_not_privileged(docs):
    pods = list(pod_specs(docs))
    assert {d["metadata"]["name"] for d, _ in pods} >= {"dashboard-api", "dashboard-web", "experiment-runner", "loadgen", "demo-app"}
    for d, spec in pods:
        name = f'{d["metadata"]["namespace"]}/{d["metadata"]["name"]}'
        pod_sc = spec.get("securityContext", {})
        assert not spec.get("hostNetwork") and not spec.get("hostPID") and not spec.get("hostIPC"), name
        assert pod_sc.get("seccompProfile", {}).get("type") == "RuntimeDefault", name
        for c in [*spec.get("initContainers", []), *spec["containers"]]:
            sc = c.get("securityContext", {})
            cname = f'{name}:{c["name"]}'
            assert pod_sc.get("runAsNonRoot") is True or sc.get("runAsNonRoot") is True, cname
            assert sc.get("runAsUser", pod_sc.get("runAsUser", 1)) != 0, cname
            assert sc.get("privileged") is not True, cname
            assert sc.get("allowPrivilegeEscalation") is False, cname
            assert "ALL" in sc.get("capabilities", {}).get("drop", []), cname
            assert not sc.get("capabilities", {}).get("add"), cname
            assert sc.get("readOnlyRootFilesystem") is True, cname
            assert "resources" in c and c["resources"].get("limits"), f"{cname} has no resource limits"


def test_images_are_placeholders_never_latest(docs):
    images = [(d["metadata"]["name"], c["image"]) for d, spec in pod_specs(docs) for c in [*spec.get("initContainers", []), *spec["containers"]]]
    assert images
    for name, image in images:
        assert re.fullmatch(r"__ACR__/[a-z0-9-]+:__TAG__", image), f"{name}: image must be an __ACR__/…:__TAG__ placeholder, got {image}"
        assert "latest" not in image


def test_helm_chart_and_dockerfiles_do_not_pin_latest_and_run_non_root():
    values = yaml.safe_load((ROOT / "helm" / "aks-demo" / "values.yaml").read_text(encoding="utf-8"))
    assert values["image"]["tag"] == "__TAG__" and values["image"]["repository"].startswith("__ACR__/")
    template = (ROOT / "helm" / "aks-demo" / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    assert "runAsNonRoot" in template and "drop:" in template and "allowPrivilegeEscalation" in template
    for dockerfile in ROOT.glob("*/Dockerfile"):
        text = dockerfile.read_text(encoding="utf-8")
        froms = re.findall(r"(?mi)^FROM\s+(\S+)", text)
        assert froms, dockerfile
        for image in froms:
            assert ":" in image and not image.endswith(":latest"), f"{dockerfile}: unpinned base image {image}"
        users = re.findall(r"(?mi)^USER\s+(\S+)", text)
        assert users and users[-1].split(":")[0] not in {"root", "0"}, f"{dockerfile}: must end with a non-root USER"
    assert re.search(r"CHAOS_IMAGE.*:[0-9]", (ROOT / "backend" / "README.md").read_text(encoding="utf-8"))


@pytest.mark.xfail(strict=True, reason="KNOWN GAP: scripts default -Tag/IMAGE_TAG to 'latest' (mutable tag + IfNotPresent); see tests/README.md")
def test_deployment_scripts_do_not_default_to_the_latest_tag():
    text = (ROOT / "scripts" / "lib" / "common.ps1").read_text(encoding="utf-8") + (ROOT / "scripts" / "deploy-all.ps1").read_text(encoding="utf-8")
    assert not re.search(r"(?i)(IMAGE_TAG\s*=\s*'latest'|\$Tag\s*=\s*'latest')", text)


# ---------------------------------------------------------------------------------------------- exposure
def test_dashboard_is_never_exposed_publicly(docs):
    services = of_kind(docs, "Service")
    assert services
    for s in services:
        assert s["spec"].get("type", "ClusterIP") == "ClusterIP", f'{s["metadata"]["name"]} must be ClusterIP'
        assert not s["spec"].get("externalIPs")
    assert of_kind(docs, "Ingress", "Gateway", "HTTPRoute") == []
    kinds = defaultdict(int)
    for d in docs:
        kinds[d["kind"]] += 1
    assert kinds["Service"] >= 5


def test_default_config_keeps_experiments_off_and_subscription_unset(docs):
    cm = next(d for d in of_kind(docs, "ConfigMap") if d["metadata"]["name"] == "demo-config")
    data = cm["data"]
    assert str(data.get("EXPERIMENTS_ENABLED", "false")).lower() == "false"
    assert str(data.get("ENABLE_EXPERIMENTAL_KUBELET_FAULT", "false")).lower() == "false"
    assert data.get("EXPECTED_SUBSCRIPTION_ID", "") == ""
    assert "RUNNER_TOKEN" not in data
    runner = next(d for d in of_kind(docs, "Deployment") if d["metadata"]["name"] == "experiment-runner")
    token_env = [e for c in runner["spec"]["template"]["spec"]["containers"] for e in c.get("env", []) if e["name"] == "RUNNER_TOKEN"]
    assert token_env and "secretKeyRef" in token_env[0]["valueFrom"] and "value" not in token_env[0]


def test_network_policies_are_default_deny_and_do_not_open_the_runner_to_the_world():
    docs = load_docs(K8S / "network-policies")
    assert any(d["metadata"]["name"] == "default-deny-all" for d in docs)
    for d in docs:
        for rule in d["spec"].get("ingress", []) or []:
            for peer in rule.get("from", []) or []:
                assert "ipBlock" not in peer or peer["ipBlock"]["cidr"] != "0.0.0.0/0", d["metadata"]["name"]
    runner = [d for d in docs if "experiment-runner" in d["metadata"]["name"]]
    assert runner, "runner network policy expected"
    for d in runner:
        sel = d["spec"]["podSelector"].get("matchLabels", {})
        if sel.get("app") == "experiment-runner" and d["spec"].get("ingress"):
            sources = [p for rule in d["spec"]["ingress"] for p in rule.get("from", [])]
            assert all(p.get("podSelector", {}).get("matchLabels", {}).get("app") == "dashboard-api" for p in sources)


def test_repository_manifest_validator_passes():
    result = subprocess.run([PY, "validate.py"], cwd=K8S, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
