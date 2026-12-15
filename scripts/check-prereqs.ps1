<#
.SYNOPSIS  Checks local development prerequisites (read-only).
.EXAMPLE   pwsh scripts/check-prereqs.ps1
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"

Write-Step 'Checking local prerequisites'
$os = if ($IsWindows) { 'Windows' } elseif ($IsMacOS) { 'macOS' } elseif ($IsLinux) { 'Linux' } else { 'Unknown' }
Write-Info "Operating system: $os ($([System.Runtime.InteropServices.RuntimeInformation]::OSDescription))"
Write-Info "PowerShell: $($PSVersionTable.PSVersion)"

$required = @(
    @{ Name = 'az';      Args = '--version'; Hint = 'https://learn.microsoft.com/cli/azure/install-azure-cli'; Required = $true },
    @{ Name = 'kubectl'; Args = 'version --client'; Hint = 'az aks install-cli'; Required = $true },
    @{ Name = 'git';     Args = '--version'; Hint = 'https://git-scm.com'; Required = $true },
    @{ Name = 'node';    Args = '--version'; Hint = 'Node.js 20+ (https://nodejs.org)'; Required = $true },
    @{ Name = 'npm';     Args = '--version'; Hint = 'Installed with Node.js'; Required = $true },
    @{ Name = 'python';  Args = '--version'; Hint = 'Python 3.11+'; Required = $true },
    @{ Name = 'docker';  Args = '--version'; Hint = 'Optional locally: images can be built with `az acr build`'; Required = $false },
    @{ Name = 'helm';    Args = 'version --short'; Hint = 'Optional (Helm chart is an alternative to YAML)'; Required = $false },
    @{ Name = 'code';    Args = '--version'; Hint = 'Optional: Visual Studio Code'; Required = $false }
)
$missing = 0
foreach ($t in $required) {
    if (Test-Command $t.Name) {
        $v = (& $t.Name ($t.Args -split ' ') 2>$null | Select-Object -First 1)
        Write-Ok ("{0,-8} {1}" -f $t.Name, $v)
    } elseif ($t.Required) { Write-Fail "$($t.Name) missing. $($t.Hint)"; $missing++ }
    else { Write-Warn "$($t.Name) not found (optional). $($t.Hint)" }
}
if ($PSVersionTable.PSVersion.Major -lt 7) { Write-Fail 'PowerShell 7+ is required (pwsh).'; $missing++ }

if (Test-Command az) {
    $acct = $null; try { $acct = Invoke-Az account show } catch { }
    if ($acct) { Write-Ok "az signed in as $($acct.user.name)" } else { Write-Warn 'az not signed in (run scripts/azure-login.ps1)' }
}
if ($missing -gt 0) { Stop-Demo "$missing required prerequisite(s) missing." $script:ExitCodes.Prereq }
Write-Ok 'All required prerequisites are present.'
exit 0
