# Shared helpers for all demo scripts. Dot-source: . "$PSScriptRoot/lib/common.ps1"
# Requires PowerShell 7+ (cross-platform: Windows, macOS, Linux).
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$env:PYTHONWARNINGS = 'ignore'   # silences noisy az extension SyntaxWarnings

$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..' '..')).Path
$script:LogDir = Join-Path $script:RepoRoot 'logs'

# Exit codes used by all scripts
$script:ExitCodes = @{ Ok = 0; Generic = 1; Prereq = 2; Auth = 3; Validation = 4; Aborted = 5; Azure = 6; Kube = 7 }

function Write-Log([string]$Line) {
    try {
        if (-not (Test-Path $script:LogDir)) { New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null }
        $file = Join-Path $script:LogDir ("demo-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))
        Add-Content -Path $file -Value ("{0} {1}" -f (Get-Date -Format 'o'), $Line)
    } catch { }
}
function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan; Write-Log "STEP $Message" }
function Write-Info([string]$Message) { Write-Host "    $Message"; Write-Log "INFO $Message" }
function Write-Ok([string]$Message)   { Write-Host "  [OK] $Message" -ForegroundColor Green; Write-Log "OK   $Message" }
function Write-Warn([string]$Message) { Write-Host "  [WARN] $Message" -ForegroundColor Yellow; Write-Log "WARN $Message" }
function Write-Fail([string]$Message) { Write-Host "  [FAIL] $Message" -ForegroundColor Red; Write-Log "FAIL $Message" }

function Stop-Demo([string]$Message, [int]$Code = 1) {
    Write-Fail $Message
    exit $Code
}

# Loads .env (KEY=VALUE) into a config hashtable with defaults; real environment variables override.
function Get-DemoConfig {
    $cfg = [ordered]@{
        AZ_SUBSCRIPTION_NAME   = 'ME-MngEnvMCAP198341-vinodsoni-1'
        AZ_RESOURCE_GROUP      = 'rg-aks-autorepair-demo'
        AZ_LOCATION            = 'eastus2'
        AZ_FALLBACK_LOCATIONS  = 'eastus,centralus'
        AKS_CLUSTER_NAME       = 'aks-autorepair-demo'
        AKS_NODE_VM_SIZE       = 'Standard_D2s_v7'
        AKS_NODE_COUNT         = '3'
        AKS_ZONES              = '1,2,3'
        DEMO_ENVIRONMENT       = 'Demo'
        DEMO_OWNER             = 'VinodSoni'
        DEMO_COST_CENTER       = 'MCAPS'
        EXPIRATION_DAYS        = '7'
        ENABLE_PROMETHEUS      = 'true'
        ALERT_EMAIL            = ''
        IMAGE_TAG              = 'latest'
        EXPERIMENT_MAX_MINUTES = '90'
    }
    $envFile = Join-Path $script:RepoRoot '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
            $k, $v = $line.Split('=', 2)
            $cfg[$k.Trim()] = $v.Trim()
        }
    }
    foreach ($k in @($cfg.Keys)) {
        $ev = [Environment]::GetEnvironmentVariable($k)
        if ($ev) { $cfg[$k] = $ev }
    }
    return $cfg
}

function Test-Command([string]$Name) { [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

# Runs az and returns parsed JSON (or text with -Raw). Throws on non-zero exit.
function Invoke-Az {
    param([switch]$Raw, [Parameter(ValueFromRemainingArguments)][string[]]$AzArgs)
    $out = if ($Raw) { & az @AzArgs -o tsv 2>$null } else { & az @AzArgs 2>$null }
    if ($LASTEXITCODE -ne 0) { throw "az $($AzArgs -join ' ') failed (exit $LASTEXITCODE)" }
    if ($Raw) { return (($out -join "`n").Trim()) }
    if (-not $out) { return $null }
    return ($out -join "`n") | ConvertFrom-Json
}

# Retry with exponential backoff for transient failures.
function Invoke-WithRetry {
    param([scriptblock]$Action, [int]$MaxAttempts = 4, [int]$InitialDelaySeconds = 5, [string]$Description = 'operation')
    $delay = $InitialDelaySeconds
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        try { return & $Action } catch {
            if ($attempt -eq $MaxAttempts) { throw }
            Write-Warn "$Description failed (attempt $attempt/$MaxAttempts): $($_.Exception.Message). Retrying in ${delay}s"
            Start-Sleep -Seconds $delay
            $delay = [Math]::Min($delay * 2, 60)
        }
    }
}

# Verifies az is logged in AND pinned to the exact demo subscription name. Returns the account object.
function Assert-DemoSubscription {
    param($Config)
    if (-not (Test-Command az)) { Stop-Demo 'Azure CLI (az) not found.' $script:ExitCodes.Prereq }
    $acct = $null
    try { $acct = Invoke-Az account show } catch { }
    if (-not $acct) { Stop-Demo 'Not logged in. Run scripts/azure-login.ps1 (interactive sign-in; MFA is never automated).' $script:ExitCodes.Auth }
    $subs = @(Invoke-Az account list --all --query "[?name=='$($Config.AZ_SUBSCRIPTION_NAME)']")
    if ($subs.Count -ne 1) { Stop-Demo "Expected exactly one subscription named '$($Config.AZ_SUBSCRIPTION_NAME)', found $($subs.Count)." $script:ExitCodes.Validation }
    $sub = $subs[0]
    if ($sub.state -ne 'Enabled') { Stop-Demo "Subscription state is '$($sub.state)'." $script:ExitCodes.Validation }
    if ($acct.id -ne $sub.id) { & az account set --subscription $sub.id 2>$null | Out-Null }
    $now = Invoke-Az account show
    if ($now.id -ne $sub.id) { Stop-Demo 'Failed to select the demo subscription.' $script:ExitCodes.Auth }
    Write-Ok "Subscription '$($now.name)' ($($now.id)) tenant $($now.tenantId)"
    return $now
}

function Confirm-Action {
    param([string]$Prompt, [string]$ExpectedText, [switch]$AutoApprove)
    if ($AutoApprove) { Write-Warn "Auto-approved: $Prompt"; return $true }
    $answer = Read-Host "$Prompt`nType '$ExpectedText' to continue"
    return ($answer -ceq $ExpectedText)
}

function Get-ExpirationDate($Config) { (Get-Date).ToUniversalTime().AddDays([int]$Config.EXPIRATION_DAYS).ToString('yyyy-MM-dd') }

function Get-DemoTags($Config) {
    return [ordered]@{
        Project        = 'AKSNodeAutoRepairDemo'
        Environment    = $Config.DEMO_ENVIRONMENT
        Owner          = $Config.DEMO_OWNER
        Purpose        = 'CustomerDemonstration'
        CostCenter     = $Config.DEMO_COST_CENTER
        ExpirationDate = (Get-ExpirationDate $Config)
    }
}

# Confirms kubectl is pointed at the demo cluster; refuses otherwise.
function Assert-DemoKubeContext {
    param($Config)
    if (-not (Test-Command kubectl)) { Stop-Demo 'kubectl not found.' $script:ExitCodes.Prereq }
    $ctx = (& kubectl config current-context 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $ctx) { Stop-Demo 'No kubectl context. Run scripts/get-credentials.ps1.' $script:ExitCodes.Kube }
    if ($ctx -ne $Config.AKS_CLUSTER_NAME) { Stop-Demo "kubectl context is '$ctx' but expected '$($Config.AKS_CLUSTER_NAME)'. Refusing to continue." $script:ExitCodes.Kube }
    Write-Ok "kubectl context '$ctx'"
}

# Writes an ARM parameters file for infra/subscription.bicep (avoids shell quoting problems with JSON values).
function New-InfraParameterFile {
    param($Config)
    $operator = ''
    try { $operator = Invoke-Az ad signed-in-user show --query id -Raw } catch { Write-Warn 'Could not resolve signed-in user object id; operator role assignment skipped.' }
    $p = [ordered]@{
        location = $Config.AZ_LOCATION; resourceGroupName = $Config.AZ_RESOURCE_GROUP; clusterName = $Config.AKS_CLUSTER_NAME
        nodeVmSize = $Config.AKS_NODE_VM_SIZE; nodeCount = [int]$Config.AKS_NODE_COUNT
        availabilityZones = @($Config.AKS_ZONES -split ',' | ForEach-Object { $_.Trim() })
        enablePrometheus = ($Config.ENABLE_PROMETHEUS -eq 'true'); alertEmail = $Config.ALERT_EMAIL
        operatorPrincipalId = $operator; tags = (Get-DemoTags $Config)
    }
    $doc = [ordered]@{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'; contentVersion = '1.0.0.0'
        parameters = [ordered]@{} }
    foreach ($k in $p.Keys) { $doc.parameters[$k] = @{ value = $p[$k] } }
    if (-not (Test-Path $script:LogDir)) { New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null }
    $file = Join-Path $script:LogDir 'infra.parameters.generated.json'
    $doc | ConvertTo-Json -Depth 6 | Set-Content -Path $file
    return $file
}

function Get-InfraOutputs {
    param($Config)
    $d = Invoke-Az deployment group show -g $Config.AZ_RESOURCE_GROUP -n 'main' --query properties.outputs
    if (-not $d) { Stop-Demo 'No deployment outputs found. Deploy infrastructure first.' $script:ExitCodes.Validation }
    $o = @{}
    foreach ($p in $d.PSObject.Properties) { $o[$p.Name] = $p.Value.value }
    return $o
}
