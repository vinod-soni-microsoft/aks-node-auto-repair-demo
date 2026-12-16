# Implementation Status

Legend: [x] done, [~] in progress, [ ] pending, [!] blocked / needs approval

## Phases (from the project brief, section 18)

- [x] 1. Analyze requirements and current Microsoft documentation (node-auto-repair page verified 2026-12; see docs/DESIGN-CONTRACT.md section 1)
- [x] 2. Create separate project folder, git repo and VS Code workspace
- [x] 3. Architecture / design contract (docs/DESIGN-CONTRACT.md)
- [x] 4. Validate local tools (az 2.94, kubectl, node, python 3.11, docker present; helm missing = optional)
- [x] 5. Infrastructure as Code (infra/) - compiles, what-if succeeded (25 resources to create, nothing deployed)
- [x] 6. Frontend and backend applications
- [x] 7. Sample Kubernetes workloads
- [x] 8. Simulation and live monitoring code (live paths unit-tested with fakes only)
- [x] 9. Controlled failure injection code (untested against a real cluster)
- [x] 10. Automated tests: backend 123, sample-app 7, loadgen 11, frontend 23, k8s validate 286, integration+security 108 (+1 xfail), Playwright 38/38
- [x] 11. Infrastructure validation and cost estimation (SKU changed to Standard_D2s_v7: D2s_v5 not offered in eastus2 for this subscription)
- [x] 12. Approval for Azure resource creation - GIVEN 2026-12-15
- [x] 13. Deployed to subscription / resource group (see "Deployment log" below)
- [x] 14. Images built and published to ACR (backend, dashboard-web, demo-app, loadgen v1/v2)
- [x] 15. Applications deployed to AKS
- [x] 16. Cluster and application health verified (scripts/validate-deployment.ps1 passes)
- [x] 17. Live functional checks: live overview, traffic, report export, KQL against live tables, live experiments (pod/drain not run; kubelet-stop run)
- [x] 18. Approval for live disruptive experiment - GIVEN 2026-12-15 (kubelet-stop on one node)
- [x] 19. Captured actual telemetry and results: native `aks-auto-repair` reboot observed - see docs/LIVE-EXPERIMENT-RESULTS.md
- [~] 20. Documentation and customer guides written; real results documented; pod-failure/cordon-drain live runs and a rehearsed customer session still pending

## Deployment log and issues fixed during deployment (2026-12-15)

| Issue | Root cause | Fix |
|---|---|---|
| AKS creation hung ~35 min | Subscription lacked feature `Microsoft.Network/AllowBringYourOwnPublicIpAddress` (public IP create failed repeatedly in MC_ group activity log) | Registered the feature + refreshed `Microsoft.Network` provider; creation then proceeded |
| Deployment failed in alerts module | `autoMitigate: true` is not allowed together with `muteActionsDuration` | Set `autoMitigate: false` in `infra/modules/alerts.bicep`; re-ran deployment (idempotent) |
| `az aks get-credentials --admin` context name | context is `<cluster>-admin` | script renames it to `<cluster>` |
| Retry helper broke `build-images.ps1` | loop variable `$i` shadowed caller variable | renamed in `scripts/lib/common.ps1` |
| Tools pods on all nodes | every node would be an invalid experiment target | tools pinned to one labelled node (`aks-demo/role=tools`) |
| No `loadgen_window` log lines | alerts/KQL depended on them; loadgen never emitted them | added `window_logger` (+ test), image `loadgen:v2` |
| KubeEvents had only Warning events | Container Insights agent config applied after agent start | restarted `ama-logs-rs` |
| KQL collector failed | `az.cmd` truncates arguments at newlines; files hold several queries | collector splits queries and joins lines |
| First kubelet-stop attempt had no effect | `azurelinux/busybox` image has no `nsenter`; runner role could not list events (403) | image -> `mcr.microsoft.com/mirror/docker/library/ubuntu:24.04`; read-only `events` added to the runner ClusterRole; rollback had worked |
| Report availability hid the outage | used only the last 300 s window | added before/during/after availability section computed from real counters; timeline de-duplicated |
| Replay of a live capture showed the end state | live captures store one node snapshot | replay derives node status over time from recorded events |

Live cluster: 3 x Standard_D2s_v7 Ready in zones 1/2/3, Kubernetes v1.36.6.

## Pre-flight findings (2026-12-15, read-only)

| Check | Result |
|---|---|
| Azure CLI authenticated | Yes; default subscription is the exact target |
| Resource group `rg-aks-autorepair-demo` | Does not exist (will be created) |
| RBAC | Owner on the subscription |
| Providers | `Microsoft.ContainerService`, `Microsoft.Compute`, `Microsoft.Chaos`, `Microsoft.Dashboard`, `Microsoft.AlertsManagement` not registered (registration needs approval) |
| Quota | Cannot be read until `Microsoft.Compute` is registered |
| Policy | Only Defender/ASC policy assignments at subscription scope |

## Known limitations / decisions log

See docs/ (known limitations) once complete.
