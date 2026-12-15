<#
.SYNOPSIS  Stops the AKS cluster (node VM compute charges stop; disks, ACR, LB/IP and monitoring continue). Idempotent.
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
$state = Invoke-Az aks show -g $cfg.AZ_RESOURCE_GROUP -n $cfg.AKS_CLUSTER_NAME --query powerState.code -Raw
if ($state -eq 'Stopped') { Write-Ok 'Cluster already stopped.'; exit 0 }
Write-Step "Stopping cluster $($cfg.AKS_CLUSTER_NAME)"
& az aks stop -g $cfg.AZ_RESOURCE_GROUP -n $cfg.AKS_CLUSTER_NAME 2>&1 | Where-Object { $_ -notmatch 'SyntaxWarning|pattern=' }
if ($LASTEXITCODE -ne 0) { Stop-Demo 'az aks stop failed.' $script:ExitCodes.Azure }
Write-Ok 'Cluster stopped. Note: stopped clusters cannot be used for auto-repair demonstrations.'
exit 0
