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
- [~] 10. Automated tests: backend 123, sample-app 7, loadgen 10, frontend 23, k8s validate 286, integration+security 108 (+1 xfail) pass; Playwright 33/38 pass, 5 events-view tests fail on an event-count expectation (8 vs 9) - to fix
- [x] 11. Infrastructure validation and cost estimation (SKU changed to Standard_D2s_v7: D2s_v5 not offered in eastus2 for this subscription)
- [!] 12. Approval for Azure resource creation (REQUIRED from user) - NOT GIVEN YET
- [ ] 13. Deploy to subscription / resource group
- [ ] 14. Build and publish container images
- [ ] 15. Deploy applications to AKS
- [ ] 16. Verify cluster and application health
- [ ] 17. Functional and end-to-end tests against the live cluster
- [!] 18. Approval for live disruptive experiment (REQUIRED from user)
- [ ] 19. Capture actual telemetry and results
- [~] 20. Documentation and customer guides written; live results/screenshots pending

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
