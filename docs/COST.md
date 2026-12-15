# Cost estimate

**These are estimates** (pay-as-you-go retail list prices, USD, East US 2, queried from the Azure Retail Prices API on 2026-12-15 by
`scripts/estimate-cost.ps1`; items marked ESTIMATE use list prices/assumptions). MCAPS credits, discounts and real log volume change actual cost.
Re-run `pwsh scripts/estimate-cost.ps1 -Save` for current numbers.

| Component | ~USD / hour | Basis |
|---|---:|---|
| 3 x Standard_D2s_v7 Linux nodes | 0.396 | Retail API (0.132/node; `Standard_D2s_v5` is not offered in eastus2 for this subscription) |
| 3 x 64-128 GiB Premium SSD OS disks | 0.074 | Retail API P10 (template uses 64 GB managed disks; P10 is a conservative upper bound) |
| ACR Basic | 0.007 | Retail API (per day / 24) |
| AKS Free tier management | 0 | no uptime SLA |
| Standard Load Balancer + outbound public IP (hourly) | 0.030 | estimate (data processing extra) |
| Log Analytics ingestion (1 GB/day assumed; 2 GB/day cap) | 0.096 | retail price x assumption |
| Managed Prometheus (~20M samples/day assumed) | 0.013 | estimate; `ENABLE_PROMETHEUS=false` removes it |
| Network / misc | 0.005 | estimate |
| **Total** | **~0.62** | |

| Usage | Estimated USD |
|---|---:|
| 8 hours | ~5 |
| 24 hours | ~15 |
| 7 days | ~104 |
| 30 days | ~447 |

Optional: Azure Chaos Studio is billed per experiment action-minute (small; not included). Stopping the cluster removes node compute (~0.29/h)
while disks, ACR, LB/IP and monitoring continue (compute is ~0.40 of the ~0.62/h). Cheapest posture: deploy just before the demo, `scripts/cleanup.ps1` after
(resources also carry an `ExpirationDate` tag 7 days out). Control levers: `ENABLE_PROMETHEUS`, `logDailyQuotaGb`, `containerInsightsInterval`
(`infra/parameters/dev-eastus2-lowcost.bicepparam`).
