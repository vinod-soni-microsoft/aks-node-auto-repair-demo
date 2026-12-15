<#
.SYNOPSIS  Runs the demo end to end: validate -> (optional register providers) -> what-if -> deploy infra -> build images -> deploy k8s -> validate.
           Each billable step still asks for explicit confirmation.
#>
[CmdletBinding()] param([switch]$RegisterProviders, [switch]$EnableExperiments, [switch]$EnableKubeletFault, [switch]$AutoApprove, [string]$Tag = 'latest')
. "$PSScriptRoot/lib/common.ps1"
function Step([string]$Script, [hashtable]$Params = @{}) {
    & (Join-Path $PSScriptRoot $Script) @Params
    if ($LASTEXITCODE -ne 0) { Stop-Demo "$Script failed (exit $LASTEXITCODE)" $LASTEXITCODE }
}
Step 'check-prereqs.ps1'
Step 'azure-login.ps1'
Step 'validate-subscription.ps1' $(if ($RegisterProviders) { @{ RegisterProviders = $true } } else { @{} })
Step 'estimate-cost.ps1'
Step 'preview-infra.ps1'
Step 'deploy-infra.ps1' $(if ($AutoApprove) { @{ AutoApprove = $true } } else { @{} })
Step 'build-images.ps1' @{ Tag = $Tag }
$k = @{ Tag = $Tag }; if ($EnableExperiments) { $k.EnableExperiments = $true }; if ($EnableKubeletFault) { $k.EnableKubeletFault = $true }
Step 'deploy-k8s.ps1' $k
Step 'validate-deployment.ps1'
Write-Ok 'Demo environment is ready. Next: scripts/start-dashboard.ps1'
exit 0
