<#
.SYNOPSIS  Signs in to Azure interactively (never automates credentials/MFA) and pins the demo subscription.
.EXAMPLE   pwsh scripts/azure-login.ps1
#>
[CmdletBinding()] param([switch]$UseDeviceCode)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig

Write-Step 'Verifying Azure CLI authentication'
$acct = $null; try { $acct = Invoke-Az account show } catch { }
if (-not $acct) {
    Write-Info 'Not signed in. Starting interactive sign-in (complete it in the browser).'
    if ($UseDeviceCode) { & az login --use-device-code | Out-Null } else { & az login | Out-Null }
    if ($LASTEXITCODE -ne 0) { Stop-Demo 'az login failed.' $script:ExitCodes.Auth }
}
$sub = Assert-DemoSubscription $cfg
Write-Info "Signed-in user: $($sub.user.name)"
exit 0
