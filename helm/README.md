# aks-demo Helm chart (optional)

An **optional alternative** to the plain YAML in `kubernetes/workloads/`. It renders the two sample workloads
(`demo-app` in `aks-demo-a` = basic, `aks-demo-b` = resilient) and lets you toggle each resiliency feature.
The scripts and the experiment-runner use the plain YAML; the chart is not required by anything else.

Validation status: `helm lint` passes and `helm template` output for the default values was compared with
`kubectl kustomize kubernetes/workloads` (identical apart from API defaults such as `successThreshold: 1`),
using Helm v3.16.4 (Dec 2026). Nothing was installed on a cluster (none exists). If you do not have Helm
installed, treat the chart as unvalidated.

## Use

```powershell
# namespaces (with Pod Security Admission labels) are NOT created by the chart
kubectl apply -f kubernetes/namespaces.yaml
helm upgrade --install aks-demo helm/aks-demo -n aks-demo-tools `
  --set image.repository=<acr-login-server>/demo-app --set image.tag=<tag>
```

Resources carry their own `namespace`, so the release namespace only stores the Helm release secret
(use any existing namespace; do not install two releases that render the same objects, and do not combine the
chart with `kubectl apply -k kubernetes/workloads` for the same cluster).

## Values

| Key | Default | Meaning |
|---|---|---|
| `image.repository` / `image.tag` | `__ACR__/demo-app` / `__TAG__` | placeholders must be overridden |
| `scenarios.<a|b>.enabled` | `true` | render that scenario |
| `scenarios.<a|b>.namespace` / `.replicas` | `aks-demo-a`,1 / `aks-demo-b`,3 | |
| `scenarios.<..>.resiliency.startupProbe` | a: `false`, b: `true` | startup probe + tuned readiness/liveness timings |
| `...resiliency.topologySpread` | a: `false`, b: `true` | zone (ScheduleAnyway) + hostname (DoNotSchedule) spread |
| `...resiliency.podAntiAffinity` | a: `false`, b: `true` | preferred hostname anti-affinity |
| `...resiliency.pdb` | a: `false`, b: `true` | PodDisruptionBudget `minAvailable: settings.pdbMinAvailable` (voluntary disruptions only) |
| `...resiliency.preStop` | a: `false`, b: `true` | preStop sleep, `terminationGracePeriodSeconds`, app drain |
| `...resiliency.tolerations` | a: `false`, b: `true` | explicit not-ready/unreachable `tolerationSeconds` (default in Kubernetes: 300) |
| `...resiliency.rollingUpdate` | a: `false`, b: `true` | `maxUnavailable: 0`, `maxSurge: 1` |
| `settings.*` | see `values.yaml` | shared timings and resources |

Pod and container `securityContext` (non-root, seccomp RuntimeDefault, read-only root FS, no capabilities) is
always rendered because the namespaces enforce the `restricted` Pod Security level.
