# Security and RBAC model

| Principal | Scope | Permissions |
|---|---|---|
| `dashboard-api` ServiceAccount | cluster | `get/list/watch` on nodes, pods, events, namespaces, deployments, replicasets, PDBs; `get/list` on `metrics.k8s.io`; `get` one ConfigMap (`remediator-config`) in `kube-system`. **No secrets, no write verbs, no exec/portforward.** |
| `experiment-runner` ServiceAccount | demo namespaces | Roles (not cluster-wide) in `aks-demo-a/b` (delete/evict pods, scale/patch deployments, apply manifests), `aks-demo-tools/loadgen` scale; `aks-demo-chaos` pod create/delete; nodes `get/list/patch` (cordon). No secrets. Off unless enabled. |
| `loadgen` | none | no API token mounted |
| Kubelet identity | ACR | `AcrPull` on the registry only |
| Operator (you) | cluster | `Azure Kubernetes Service RBAC Cluster Admin` + `Cluster User` on this cluster only (optional Bicep parameter) |
| GitHub OIDC identity | demo RG | federated credential, no secrets; see [CI-CD-OIDC.md](CI-CD-OIDC.md) |

Controls: Pod Security Admission `restricted` on all namespaces except `aks-demo-chaos` (privileged, empty by default, ResourceQuota);
non-root, read-only root FS, all capabilities dropped, seccomp RuntimeDefault; ClusterIP services only (access by port-forward);
runner token generated at deploy time and stored only as a Kubernetes Secret; optional NetworkPolicies (default deny; Cilium engine
is enabled by the infra); ACR admin disabled; no credentials/kubeconfig/tokens in source control (`.gitignore`, security tests scan for them).

Known trade-offs for a demo (documented, parameterised): API server is public (authenticated; set `authorizedIpRanges` to restrict), local
accounts enabled for convenience (`disableLocalAccounts=true` for stricter posture), Log Analytics data is retained 30 days.
