<#
.SYNOPSIS  Estimates demo cost using the public Azure Retail Prices API (no auth) with clearly labelled estimates
           where no API price exists. Read-only. Writes docs/COST-ESTIMATE.generated.md when -Save is used.
.NOTES     Output is an ESTIMATE (pay-as-you-go retail list prices, USD). Actual billing depends on usage, discounts and MCAPS credits.
#>
[CmdletBinding()] param([string]$Location, [double]$LogIngestGBPerDay = 1.0, [switch]$Save)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if ($Location) { $cfg.AZ_LOCATION = $Location }
$loc = $cfg.AZ_LOCATION
$nodes = [int]$cfg.AKS_NODE_COUNT

function Get-Retail([string]$Filter) {
    $uri = 'https://prices.azure.com/api/retail/prices?api-version=2023-01-01-preview&$filter=' + [uri]::EscapeDataString($Filter)
    try { return @((Invoke-WithRetry -Description 'retail prices' -Action { Invoke-RestMethod -Uri $uri -TimeoutSec 30 }).Items) } catch { return @() }
}

Write-Step "Querying Azure Retail Prices API for $loc"
$rows = @()   # name, unit, unitPrice(per hour), source
$vm = Get-Retail "serviceName eq 'Virtual Machines' and armRegionName eq '$loc' and armSkuName eq '$($cfg.AKS_NODE_VM_SIZE)' and priceType eq 'Consumption'" |
      Where-Object { $_.productName -notmatch 'Windows' -and $_.skuName -notmatch 'Spot|Low Priority' } | Select-Object -First 1
$vmHr = if ($vm) { [double]$vm.retailPrice } else { 0.096 }
$rows += [pscustomobject]@{ Item = "$nodes x $($cfg.AKS_NODE_VM_SIZE) Linux nodes"; PerHour = $vmHr * $nodes; Source = $(if ($vm) { 'Retail API' } else { 'ESTIMATE (API unavailable)' }) }

$disk = Get-Retail "serviceName eq 'Storage' and armRegionName eq '$loc' and skuName eq 'P10 LRS' and priceType eq 'Consumption'" | Select-Object -First 1
$diskMonth = if ($disk) { [double]$disk.retailPrice } else { 19.71 }
$rows += [pscustomobject]@{ Item = "$nodes x 128 GiB Premium SSD OS disks (P10)"; PerHour = $diskMonth * $nodes / 730; Source = $(if ($disk) { 'Retail API (per month /730)' } else { 'ESTIMATE' }) }

$acr = Get-Retail "serviceName eq 'Container Registry' and armRegionName eq '$loc' and skuName eq 'Basic'" | Where-Object { $_.retailPrice -gt 0 -and $_.meterName -match 'Registry Unit' } | Select-Object -First 1
if (-not $acr) { $acr = Get-Retail "serviceName eq 'Container Registry' and armRegionName eq '$loc' and skuName eq 'Basic'" | Where-Object { $_.retailPrice -gt 0 } | Select-Object -First 1 }
$acrDay = if ($acr) { [double]$acr.retailPrice } else { 0.167 }
$rows += [pscustomobject]@{ Item = 'Azure Container Registry Basic'; PerHour = $acrDay / 24; Source = $(if ($acr) { 'Retail API (per day /24)' } else { 'ESTIMATE' }) }

$rows += [pscustomobject]@{ Item = 'AKS Free tier management'; PerHour = 0.0; Source = 'Free tier (no uptime SLA)' }
$rows += [pscustomobject]@{ Item = 'Standard Load Balancer + 1 outbound public IP (rules/IP hourly only)'; PerHour = 0.025 + 0.005; Source = 'ESTIMATE (list price; data processing extra)' }

$la = Get-Retail "serviceName eq 'Log Analytics' and armRegionName eq '$loc' and meterName eq 'Pay-as-you-go Data Ingestion'" | Select-Object -First 1
if (-not $la) { $la = Get-Retail "serviceName eq 'Azure Monitor' and armRegionName eq '$loc' and meterName eq 'Pay-as-you-go Data Ingestion'" | Select-Object -First 1 }
$laGb = if ($la) { [double]$la.retailPrice } else { 2.30 }
$rows += [pscustomobject]@{ Item = "Log Analytics ingestion ($LogIngestGBPerDay GB/day assumed; first 5 GB/month free per billing account not applied)"; PerHour = $laGb * $LogIngestGBPerDay / 24; Source = $(if ($la) { 'Retail API x assumed volume' } else { 'ESTIMATE x assumed volume' }) }
$rows += [pscustomobject]@{ Item = 'Managed Prometheus (ingestion ~ 20M samples/day assumed @ $0.16 per 10M)'; PerHour = (20 * 0.016) / 24; Source = 'ESTIMATE (verify on pricing page); disable with ENABLE_PROMETHEUS=false' }
$rows += [pscustomobject]@{ Item = 'Network egress / misc (port-forward only, minimal)'; PerHour = 0.005; Source = 'ESTIMATE' }

$perHour = ($rows | Measure-Object PerHour -Sum).Sum
$rows | Format-Table Item, @{n='USD/hour';e={'{0:N4}' -f $_.PerHour}}, Source -AutoSize -Wrap | Out-String | Write-Host
$periods = [ordered]@{ '8 hours' = 8; '24 hours' = 24; '7 days' = 168; '30 days' = 720 }
$table = $periods.GetEnumerator() | ForEach-Object { [pscustomobject]@{ Duration = $_.Key; 'Estimated USD' = ('{0:N2}' -f ($perHour * $_.Value)) } }
$table | Format-Table -AutoSize | Out-String | Write-Host
Write-Info 'Optional Azure Chaos Studio: billed per experiment action-minute (small); not included. Stopping the cluster (scripts/stop-cluster.ps1) removes node VM compute charges but disks, ACR, public IP, LB and monitoring continue.'
Write-Warn 'These are ESTIMATES based on pay-as-you-go retail list prices. MCAPS credits/discounts and real log volume will change actual cost.'

if ($Save) {
    $md = "# Generated cost estimate`n`nRegion: $loc, generated $(Get-Date -Format 'yyyy-MM-dd') UTC. Retail list prices (USD), **estimates**.`n`n| Item | USD/hour | Source |`n|---|---:|---|`n"
    $md += ($rows | ForEach-Object { "| $($_.Item) | $('{0:N4}' -f $_.PerHour) | $($_.Source) |" }) -join "`n"
    $md += "`n`n| Duration | Estimated USD |`n|---|---:|`n" + (($table | ForEach-Object { "| $($_.Duration) | $($_.'Estimated USD') |" }) -join "`n")
    Set-Content -Path (Join-Path $script:RepoRoot 'docs/COST-ESTIMATE.generated.md') -Value $md
    Write-Ok 'Saved docs/COST-ESTIMATE.generated.md'
}
exit 0
