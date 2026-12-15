# Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `validate-subscription` fails on providers | Run with `-RegisterProviders` (approval required; non-billable). Quota can only be read once `Microsoft.Compute` is registered. |
| Deployment fails: SKU/quota in East US 2 | Re-run with `-Location eastus` or `centralus`, or request DSv5 quota. |
| ACR build fails / tasks blocked | `pwsh scripts/build-images.ps1 -UseLocalDocker` |
| `kubectl` context mismatch | `pwsh scripts/get-credentials.ps1` (context is named after the cluster; scripts refuse other contexts). |
| `kubelogin not found` | `az aks install-cli`, or accept the local-admin fallback (local accounts are enabled in the demo). |
| Dashboard shows "Live telemetry unavailable" | dashboard-api cannot reach the Kubernetes API (RBAC, pod not ready). `kubectl logs -n aks-demo-tools deploy/dashboard-api`. The UI never falls back to simulated data in Live mode. |
| Experiment buttons disabled / "read-only" | Runner is off (default). Redeploy with `deploy-k8s.ps1 -EnableExperiments`. |
| No `NodeNotReady`/`NodeReboot*` in Log Analytics | Normal-type events need `monitoring/agent-config/container-azm-ms-agentconfig.yaml` (applied by `deploy-k8s.ps1`). |
| Port-forward drops | It binds to one pod; `start-dashboard.ps1` reconnects automatically. |
| Auto-repair never starts after a fault | Expected possibility: detection window (10 min) + >= 5 min unhealthy; shutdown taint and other documented exclusions; best effort. See [KNOWN-LIMITATIONS.md](KNOWN-LIMITATIONS.md). Use Replay/Simulation as fallback. |
| Node stays NotReady after an experiment | Press **Stop experiment**; then follow the manual fallback in `chaos/README.md`. |
| `nginx: host not found in upstream dashboard-api` | The frontend pod started before the Service existed; it restarts automatically (or `kubectl rollout restart deploy/dashboard-web -n aks-demo-tools`). |
