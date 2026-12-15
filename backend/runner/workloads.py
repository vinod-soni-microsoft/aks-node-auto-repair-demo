"""Workload deploy/delete from baked-in manifests; only aks-demo-a / aks-demo-b objects are ever touched."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from .audit import AuditLog
from .config import SCENARIO_NAMESPACE, RunnerSettings
from .kube import KubeOps

log = logging.getLogger("runner.workloads")
PART_OF_LABEL = ("app.kubernetes.io/part-of", "aks-node-auto-repair-demo")


class WorkloadError(Exception):
    def __init__(self, status: int, code: str, **extra: Any):
        super().__init__(code)
        self.status = status
        self.body = {"detail": code, **extra}


def select_documents(manifest_dir: Path, key: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (documents for namespace aks-demo-<key>, skipped descriptions)."""
    if key not in SCENARIO_NAMESPACE:
        raise WorkloadError(404, "unknown_workload", allowed=sorted(SCENARIO_NAMESPACE))
    namespace = SCENARIO_NAMESPACE[key]
    if not manifest_dir.is_dir():
        raise WorkloadError(404, "manifest_dir_not_found", path=str(manifest_dir))
    selected: list[dict[str, Any]] = []
    skipped: list[str] = []
    for path in sorted([*manifest_dir.rglob("*.yaml"), *manifest_dir.rglob("*.yml")]):
        for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            if not isinstance(doc, dict) or "kind" not in doc:
                continue
            meta = doc.get("metadata") or {}
            label = f"{doc['kind']}/{meta.get('name', '?')} ({path.name})"
            is_own_namespace_obj = doc["kind"] == "Namespace" and meta.get("name") == namespace
            if is_own_namespace_obj or meta.get("namespace") == namespace:
                selected.append(doc)
            else:
                skipped.append(label)
    # Namespace first so namespaced objects can be created.
    selected.sort(key=lambda d: d["kind"] != "Namespace")
    return selected, skipped


def deploy(kube: KubeOps, settings: RunnerSettings, audit: AuditLog, key: str) -> dict[str, Any]:
    docs, skipped = select_documents(settings.workload_dir, key)
    if not docs:
        raise WorkloadError(404, "no_manifests_for_workload", namespace=SCENARIO_NAMESPACE[key], skipped=skipped)
    applied = []
    for doc in docs:
        labels = doc.setdefault("metadata", {}).setdefault("labels", {})
        labels.setdefault(*PART_OF_LABEL)
        ref = f"{doc['kind']}/{doc['metadata']['name']}"
        audit.record("workload_apply", workload=key, object=ref)
        applied.append(kube.apply_manifest(doc))
    return {"workload": key, "namespace": SCENARIO_NAMESPACE[key], "applied": applied, "skipped": skipped}


def delete(kube: KubeOps, settings: RunnerSettings, audit: AuditLog, key: str) -> dict[str, Any]:
    docs, skipped = select_documents(settings.workload_dir, key)
    deleted = []
    for doc in reversed(docs):
        if doc["kind"] == "Namespace":
            continue  # the namespace is kept; only workload objects are removed
        audit.record("workload_delete", workload=key, object=f"{doc['kind']}/{doc['metadata']['name']}")
        deleted.append(kube.delete_manifest(doc))
    return {"workload": key, "namespace": SCENARIO_NAMESPACE[key], "deleted": deleted, "skipped": skipped}
