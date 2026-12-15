<#
.SYNOPSIS  Previews infrastructure changes (what-if) without creating anything.
           Uses the subscription-scope wrapper (infra/subscription.bicep) so it works before the resource group exists.
#>
[CmdletBinding()] param([string]$Location)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if ($Location) { $cfg.AZ_LOCATION = $Location }
$sub = Assert-DemoSubscription $cfg

$tags = Get-DemoTags $cfg
$wrapper = Join-Path $script:RepoRoot 'infra/subscription.bicep'
if (-not (Test-Path $wrapper)) { Stop-Demo 'infra/subscription.bicep not found.' $script:ExitCodes.Validation }

$paramFile = New-InfraParameterFile $cfg
Write-Step 'Running what-if (no resources are created)'
Write-Info "Target: subscription $($sub.name), RG $($cfg.AZ_RESOURCE_GROUP), region $($cfg.AZ_LOCATION)"
& az deployment sub what-if --location $cfg.AZ_LOCATION --name "aks-autorepair-demo-whatif" --template-file $wrapper --parameters "@$paramFile" 2>&1 |
    Where-Object { $_ -notmatch 'SyntaxWarning|pattern="' } | Tee-Object -FilePath (Join-Path $script:RepoRoot 'reports/whatif-latest.txt')
if ($LASTEXITCODE -ne 0) { Stop-Demo 'what-if failed. See output above.' $script:ExitCodes.Azure }
Write-Ok 'what-if completed. Review the output, the cost estimate (scripts/estimate-cost.ps1) and then approve deployment.'
exit 0
