# Generated cost estimate

Region: eastus2, generated 2026-12-15 UTC. Retail list prices (USD), **estimates**.

| Item | USD/hour | Source |
|---|---:|---|
| 3 x Standard_D2s_v7 Linux nodes | 0.3960 | Retail API |
| 3 x 128 GiB Premium SSD OS disks (P10) | 0.0736 | Retail API (per month /730) |
| Azure Container Registry Basic | 0.0069 | Retail API (per day /24) |
| AKS Free tier management | 0.0000 | Free tier (no uptime SLA) |
| Standard Load Balancer + 1 outbound public IP (rules/IP hourly only) | 0.0300 | ESTIMATE (list price; data processing extra) |
| Log Analytics ingestion (1 GB/day assumed; first 5 GB/month free per billing account not applied) | 0.0958 | ESTIMATE x assumed volume |
| Managed Prometheus (ingestion ~ 20M samples/day assumed @ $0.16 per 10M) | 0.0133 | ESTIMATE (verify on pricing page); disable with ENABLE_PROMETHEUS=false |
| Network egress / misc (port-forward only, minimal) | 0.0050 | ESTIMATE |

| Duration | Estimated USD |
|---|---:|
| 8 hours | 4.97 |
| 24 hours | 14.90 |
| 7 days | 104.29 |
| 30 days | 446.94 |
