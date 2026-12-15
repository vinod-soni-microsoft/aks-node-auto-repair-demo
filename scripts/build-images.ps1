<#
.SYNOPSIS  Builds the four container images in Azure Container Registry (ACR Tasks) and publishes them.
           Falls back to local `docker build` + push when ACR Tasks is unavailable.
#>
[CmdletBinding()] param([string]$Tag, [switch]$UseLocalDocker, [string[]]$Only)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if (-not $Tag) { $Tag = $cfg.IMAGE_TAG }
$null = Assert-DemoSubscription $cfg
$o = Get-InfraOutputs $cfg
$acr = $o.acrName; $server = $o.acrLoginServer
$root = $script:RepoRoot

# name, context, dockerfile (relative to repo root)
$images = @(
    @{ Name = 'demo-app';      Context = 'sample-app';   File = 'sample-app/Dockerfile' },
    @{ Name = 'loadgen';       Context = 'load-testing'; File = 'load-testing/Dockerfile' },
    @{ Name = 'dashboard-web'; Context = 'frontend';     File = 'frontend/Dockerfile' },
    @{ Name = 'backend';       Context = '.';            File = 'backend/Dockerfile' }
)
if ($Only) { $images = $images | Where-Object { $_.Name -in $Only } }

if ($UseLocalDocker) { & az acr login -n $acr 2>&1 | Out-Null }
foreach ($i in $images) {
    Write-Step "Image $($i.Name):$Tag"
    $ref = "$($i.Name):$Tag"
    Push-Location $root
    try {
        if ($UseLocalDocker) {
            & docker build -f $i.File -t "$server/$ref" $i.Context
            if ($LASTEXITCODE -ne 0) { Stop-Demo "docker build failed for $($i.Name)" $script:ExitCodes.Generic }
            & docker push "$server/$ref"
            if ($LASTEXITCODE -ne 0) { Stop-Demo "docker push failed for $($i.Name)" $script:ExitCodes.Azure }
        } else {
            Invoke-WithRetry -Description "az acr build $($i.Name)" -MaxAttempts 2 -Action {
                & az acr build -r $acr -t $ref -f $i.File $i.Context --no-logs 2>&1 | Where-Object { $_ -notmatch 'SyntaxWarning|pattern=' }
                if ($LASTEXITCODE -ne 0) { throw "acr build failed (exit $LASTEXITCODE)" }
            }
        }
    } catch { Write-Fail $_.Exception.Message; Stop-Demo "Image build failed for $($i.Name). If ACR Tasks is blocked, re-run with -UseLocalDocker." $script:ExitCodes.Azure }
    finally { Pop-Location }
    Write-Ok "$server/$ref"
}
Write-Step 'Repositories in ACR'
& az acr repository list -n $acr -o tsv 2>$null
exit 0
