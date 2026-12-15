<#
.SYNOPSIS  Exports a demonstration report (HTML/JSON/Markdown) from the dashboard API of the deployed cluster
           (live data) or of a local backend (simulation) into reports/.
.EXAMPLE   pwsh scripts/export-results.ps1 -Mode live -Format html
#>
[CmdletBinding()] param([ValidateSet('live', 'simulation')][string]$Mode = 'live', [ValidateSet('html', 'json', 'md')][string]$Format = 'html',
                        [string]$BaseUrl, [switch]$Customer)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$pf = $null
if (-not $BaseUrl) {
    if ($Mode -eq 'live') {
        Assert-DemoKubeContext $cfg
        $port = Get-Random -Minimum 19000 -Maximum 19900
        $pf = Start-Process kubectl -ArgumentList 'port-forward', '-n', 'aks-demo-tools', 'svc/dashboard-api', "${port}:8000" -PassThru -WindowStyle Hidden
        $BaseUrl = "http://localhost:$port"; Start-Sleep 4
    } else { $BaseUrl = 'http://localhost:8000' }
}
try {
    Write-Step "Requesting $Format report ($Mode) from $BaseUrl"
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $file = Join-Path $script:RepoRoot "reports/demo-report-$Mode-$stamp.$Format"
    $body = @{ mode = $Mode; format = $Format; customer = [bool]$Customer } | ConvertTo-Json
    Invoke-WebRequest "$BaseUrl/api/report" -Method Post -ContentType 'application/json' -Body $body -OutFile $file -TimeoutSec 60
    Write-Ok "Report saved: $file"
} catch { Stop-Demo "Report export failed: $($_.Exception.Message)" $script:ExitCodes.Generic }
finally { if ($pf -and -not $pf.HasExited) { Stop-Process -Id $pf.Id -Force -ErrorAction SilentlyContinue } }
exit 0
