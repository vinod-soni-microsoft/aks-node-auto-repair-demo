<#
.SYNOPSIS  Fetches AKS credentials for the demo cluster with the context named after the cluster
           (kubelogin/Entra auth is used when the cluster has local accounts disabled).
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
Write-Step 'Getting AKS credentials'
$useAdmin = -not (Test-Command kubelogin)
if ($useAdmin) { Write-Warn 'kubelogin not found (install with: az aks install-cli). Falling back to local admin credentials (local accounts are enabled in this demo).' }
$azArgs = @('aks', 'get-credentials', '-g', $cfg.AZ_RESOURCE_GROUP, '-n', $cfg.AKS_CLUSTER_NAME, '--overwrite-existing', '--context', $cfg.AKS_CLUSTER_NAME)
if ($useAdmin) { $azArgs += '--admin' }
& az @azArgs 2>&1 | Where-Object { $_ -notmatch 'SyntaxWarning|pattern=' }
if ($LASTEXITCODE -ne 0) { Stop-Demo 'az aks get-credentials failed.' $script:ExitCodes.Azure }
if (-not $useAdmin) { & kubelogin convert-kubeconfig -l azurecli 2>$null | Out-Null }
else {
    $adminCtx = "$($cfg.AKS_CLUSTER_NAME)-admin"
    if ((& kubectl config get-contexts -o name 2>$null) -contains $adminCtx) {
        & kubectl config delete-context $cfg.AKS_CLUSTER_NAME 2>$null | Out-Null
        & kubectl config rename-context $adminCtx $cfg.AKS_CLUSTER_NAME | Out-Null
    }
    & kubectl config use-context $cfg.AKS_CLUSTER_NAME | Out-Null
}
Assert-DemoKubeContext $cfg
& kubectl get nodes -o wide
exit 0
