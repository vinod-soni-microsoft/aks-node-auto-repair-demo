<#
.SYNOPSIS  Deploys the Azure infrastructure (RG + AKS + ACR + monitoring) into the dedicated demo resource group.
           Billable. Requires explicit confirmation (type DEPLOY) or -AutoApprove (CI only).
#>
[CmdletBinding()] param([string]$Location, [switch]$AutoApprove)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if ($Location) { $cfg.AZ_LOCATION = $Location }
$sub = Assert-DemoSubscription $cfg

Write-Step 'Pre-deployment guard rails'
if ((& az group exists -n $cfg.AZ_RESOURCE_GROUP 2>$null) -eq 'true') {
    $rg = Invoke-Az group show -n $cfg.AZ_RESOURCE_GROUP
    if ($rg.tags.Project -ne 'AKSNodeAutoRepairDemo') { Stop-Demo "Resource group exists but is not owned by this demo (Project tag mismatch). Refusing." $script:ExitCodes.Validation }
    Write-Warn 'Resource group already exists (owned by this demo); deployment is incremental/idempotent.'
}
$tags = Get-DemoTags $cfg
Write-Info "Subscription: $($sub.name) ($($sub.id))"
Write-Info "Resource group: $($cfg.AZ_RESOURCE_GROUP) in $($cfg.AZ_LOCATION)"
Write-Info "Cluster: $($cfg.AKS_CLUSTER_NAME), $($cfg.AKS_NODE_COUNT) x $($cfg.AKS_NODE_VM_SIZE), zones $($cfg.AKS_ZONES)"
Write-Info "Tags: $(($tags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ')"
if (-not (Confirm-Action -Prompt 'This will create BILLABLE Azure resources (see scripts/estimate-cost.ps1).' -ExpectedText 'DEPLOY' -AutoApprove:$AutoApprove)) {
    Stop-Demo 'Deployment cancelled.' $script:ExitCodes.Aborted
}

$wrapper = Join-Path $script:RepoRoot 'infra/subscription.bicep'
$paramFile = New-InfraParameterFile $cfg
Write-Step 'Deploying (this typically takes 8-15 minutes)'
$out = & az deployment sub create --location $cfg.AZ_LOCATION --name 'aks-autorepair-demo' --template-file $wrapper --parameters "@$paramFile" -o json 2>&1
$text = ($out | Where-Object { $_ -notmatch 'SyntaxWarning|pattern="' }) -join "`n"
if ($LASTEXITCODE -ne 0) { Write-Host $text; Stop-Demo 'Deployment failed. Inspect the error above, fix the root cause and re-run (idempotent).' $script:ExitCodes.Azure }
Write-Ok 'Deployment succeeded.'
$o = Get-InfraOutputs $cfg
$o.GetEnumerator() | Sort-Object Name | ForEach-Object { Write-Info "$($_.Name) = $($_.Value)" }
& "$PSScriptRoot/get-credentials.ps1"
exit 0
