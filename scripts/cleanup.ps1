<#
.SYNOPSIS  Cleans up the demo environment. Deletes ONLY the dedicated demo resource group (which also removes the
           AKS-managed node resource group), after verifying subscription, RG name and ownership tags.
.PARAMETER Preview  Lists what would be deleted and exits (also available as -WhatIf).
#>
[CmdletBinding(SupportsShouldProcess)] param([switch]$Preview, [switch]$AutoApprove)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$isPreview = $Preview -or $WhatIfPreference
$sub = Assert-DemoSubscription $cfg
$rgName = $cfg.AZ_RESOURCE_GROUP

Write-Step '1/6 Verifying resource group and ownership tags'
if ((& az group exists -n $rgName 2>$null) -ne 'true') { Write-Ok "Resource group '$rgName' does not exist. Nothing to clean."; exit 0 }
$rg = Invoke-Az group show -n $rgName
$expected = @{ Project = 'AKSNodeAutoRepairDemo'; Purpose = 'CustomerDemonstration' }
foreach ($k in $expected.Keys) {
    if ($rg.tags.$k -ne $expected[$k]) { Stop-Demo "Tag '$k' on '$rgName' is '$($rg.tags.$k)', expected '$($expected[$k])'. Refusing to delete." $script:ExitCodes.Validation }
}
if ($rgName -ne 'rg-aks-autorepair-demo' -and -not $env:ALLOW_CUSTOM_RG_CLEANUP) { Stop-Demo "Unexpected resource group name '$rgName'." $script:ExitCodes.Validation }
Write-Ok "Verified '$rgName' in subscription '$($sub.name)' with ownership tags."

Write-Step '2/6 Resources scheduled for deletion'
$res = @(Invoke-Az resource list -g $rgName --query "[].{name:name,type:type}")
$res | Sort-Object type, name | ForEach-Object { Write-Info "$($_.type)  $($_.name)" }
$mc = Invoke-Az aks show -g $rgName -n $cfg.AKS_CLUSTER_NAME --query nodeResourceGroup -Raw 2>$null
if ($mc) { Write-Info "AKS-managed node resource group (deleted automatically with the cluster): $mc" }
if ($isPreview) { Write-Ok 'Preview only. Nothing deleted.'; exit 0 }

Write-Step '3/6 Stopping any active experiment (best effort)'
if (Test-Command kubectl) {
    $ctx = (& kubectl config current-context 2>$null)
    if ($ctx -eq $cfg.AKS_CLUSTER_NAME) {
        & kubectl uncordon --selector '!node-role.kubernetes.io/control-plane' 2>$null | Out-Null
        & kubectl delete pods -n aks-demo-chaos --all --ignore-not-found --timeout=30s 2>$null | Out-Null
        Write-Ok 'Nodes uncordoned and chaos pods removed.'
    } else { Write-Info 'kubectl context is not the demo cluster; skipping.' }
}

Write-Step '4/6 Confirmation'
if (-not (Confirm-Action -Prompt "This will PERMANENTLY DELETE resource group '$rgName' and everything in it." -ExpectedText "DELETE $rgName" -AutoApprove:$AutoApprove)) {
    Stop-Demo 'Cleanup cancelled.' $script:ExitCodes.Aborted
}

Write-Step '5/6 Deleting resource group (waits for completion)'
& az group delete -n $rgName --yes 2>&1 | Where-Object { $_ -notmatch 'SyntaxWarning|pattern=' }
if ($LASTEXITCODE -ne 0) { Stop-Demo 'Deletion failed; re-run or inspect with the Azure portal.' $script:ExitCodes.Azure }

Write-Step '6/6 Verifying cleanup'
$still = (& az group exists -n $rgName 2>$null) -eq 'true'
if ($still) { Stop-Demo "Resource group '$rgName' still exists." $script:ExitCodes.Azure }
if ($mc) {
    if ((& az group exists -n $mc 2>$null) -eq 'true') { Write-Warn "Node resource group $mc still exists; it should disappear shortly. Re-check later." }
}
$leftovers = @(Invoke-Az resource list --tag Project=AKSNodeAutoRepairDemo --query "[].{name:name,rg:resourceGroup}")
if ($leftovers.Count) { Write-Warn 'Resources still tagged Project=AKSNodeAutoRepairDemo (review manually):'; $leftovers | ForEach-Object { Write-Info "$($_.rg)/$($_.name)" } }
else { Write-Ok 'No remaining resources tagged for this demo.' }
Write-Ok 'Cleanup complete. The subscription and unrelated resources were not touched.'
exit 0
