<#
.SYNOPSIS  Validates the target subscription, RBAC, resource providers, quota, regional availability,
           Azure Policy and resource-group state. Read-only unless -RegisterProviders is specified.
.PARAMETER RegisterProviders  Registers missing resource providers (non-billable, subscription-level change).
#>
[CmdletBinding()] param([switch]$RegisterProviders, [string]$Location)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if ($Location) { $cfg.AZ_LOCATION = $Location }
$problems = @()

Write-Step '1/6 Subscription and tenant'
$sub = Assert-DemoSubscription $cfg

Write-Step '2/6 RBAC (signed-in principal must be able to create resources and role assignments)'
$assignments = @(Invoke-Az role assignment list --assignee $sub.user.name --include-inherited --all --query "[].{role:roleDefinitionName,scope:scope}")
$assignments | ForEach-Object { Write-Info "$($_.role) @ $($_.scope)" }
$scopePrefix = "/subscriptions/$($sub.id)"
$ok = $assignments | Where-Object { $_.role -in 'Owner' -or ($_.role -eq 'Contributor') -and $_.scope -like "$scopePrefix*" }
$canAssign = $assignments | Where-Object { $_.role -in 'Owner', 'User Access Administrator' }
if (-not $ok) { $problems += 'Need Owner or Contributor on the subscription.' } else { Write-Ok 'Create permission present.' }
if (-not $canAssign) { $problems += 'Need Owner/User Access Administrator to create role assignments (AcrPull etc.).' } else { Write-Ok 'Role assignment permission present.' }

Write-Step '3/6 Resource provider registration'
$providers = 'Microsoft.ContainerService', 'Microsoft.ContainerRegistry', 'Microsoft.OperationalInsights', 'Microsoft.Insights',
             'Microsoft.Monitor', 'Microsoft.AlertsManagement', 'Microsoft.Compute', 'Microsoft.Network', 'Microsoft.ManagedIdentity',
             'Microsoft.Authorization', 'Microsoft.Dashboard', 'Microsoft.Chaos', 'Microsoft.Storage', 'Microsoft.KubernetesConfiguration'
foreach ($p in $providers) {
    $state = Invoke-Az provider show -n $p --query registrationState -Raw
    if ($state -eq 'Registered') { Write-Ok "$p Registered"; continue }
    if ($RegisterProviders) {
        Write-Warn "$p is $state - registering"
        & az provider register -n $p 2>$null | Out-Null
    } else {
        Write-Warn "$p is $state"
        $problems += "Provider $p not registered (re-run with -RegisterProviders after approval)."
    }
}
if ($RegisterProviders) {
    Write-Info 'Waiting for registration (up to 10 minutes)...'
    $deadline = (Get-Date).AddMinutes(10)
    do {
        Start-Sleep 10
        $pending = $providers | Where-Object { (Invoke-Az provider show -n $_ --query registrationState -Raw) -ne 'Registered' }
    } while ($pending -and (Get-Date) -lt $deadline)
    if ($pending) { $problems += "Still registering: $($pending -join ', ')" } else { Write-Ok 'All providers registered.'; $problems = @($problems | Where-Object { $_ -notmatch '^Provider ' }) }
}

Write-Step "4/6 Regional availability and VM quota ($($cfg.AZ_LOCATION))"
if ((Invoke-Az provider show -n Microsoft.Compute --query registrationState -Raw) -eq 'Registered') {
    $needed = [int]$cfg.AKS_NODE_COUNT * 2   # 2 vCPU per node (D2s-class SKUs)
    foreach ($loc in (@($cfg.AZ_LOCATION) + ($cfg.AZ_FALLBACK_LOCATIONS -split ','))) {
        $sku = @(Invoke-Az vm list-skus -l $loc --size $cfg.AKS_NODE_VM_SIZE --resource-type virtualMachines --query "[?name=='$($cfg.AKS_NODE_VM_SIZE)'].{zones:locationInfo[0].zones,family:family,restrictions:restrictions[].reasonCode}")
        $family = if ($sku.Count) { $sku[0].family } else { '' }
        $usage = @(Invoke-Az vm list-usage -l $loc --query "[?name.value=='$family' || name.value=='cores'].{n:name.value,cur:currentValue,lim:limit}")
        $fam = $usage | Where-Object n -eq $family
        $tot = $usage | Where-Object n -eq 'cores'
        $skuOk = $sku.Count -gt 0 -and -not ($sku[0].restrictions)
        $quotaOk = $fam -and ($fam.lim - $fam.cur) -ge $needed -and $tot -and ($tot.lim - $tot.cur) -ge $needed
        $zones = if ($sku.Count) { ($sku[0].zones -join ',') } else { 'n/a' }
        $msg = "$loc : SKU $($cfg.AKS_NODE_VM_SIZE) available=$skuOk zones=[$zones] family '$family' vCPU free=$(if($fam){$fam.lim-$fam.cur}else{'?'}) total vCPU free=$(if($tot){$tot.lim-$tot.cur}else{'?'}) (need $needed)"
        if ($skuOk -and $quotaOk) { Write-Ok $msg } else { Write-Warn $msg }
        if ($loc -eq $cfg.AZ_LOCATION -and -not ($skuOk -and $quotaOk)) { $problems += "Preferred region $loc lacks SKU/quota; consider a fallback region or quota increase." }
    }
} else { Write-Warn 'Microsoft.Compute not registered; quota cannot be checked yet.'; }

Write-Step '5/6 Azure Policy (assignments that may restrict deployment)'
$pol = @(Invoke-Az policy assignment list --query "[].{n:displayName,mode:enforcementMode}")
if ($pol.Count) { $pol | ForEach-Object { Write-Info "$($_.n) [$($_.mode)]" } } else { Write-Info 'No policy assignments at subscription scope.' }
Write-Info 'Deny-effect policies are fully evaluated by the what-if/validation step (scripts/preview-infra.ps1).'

Write-Step '6/6 Resource group'
$exists = (& az group exists -n $cfg.AZ_RESOURCE_GROUP 2>$null) -eq 'true'
if ($exists) {
    $rg = Invoke-Az group show -n $cfg.AZ_RESOURCE_GROUP
    $owner = $rg.tags.Project
    if ($owner -eq 'AKSNodeAutoRepairDemo') { Write-Ok "Resource group exists and is owned by this demo (tags verified)." }
    else { $problems += "Resource group '$($cfg.AZ_RESOURCE_GROUP)' exists but is NOT tagged Project=AKSNodeAutoRepairDemo. Refusing to use it." }
} else { Write-Ok "Resource group '$($cfg.AZ_RESOURCE_GROUP)' does not exist and will be created." }

if ($problems.Count) {
    Write-Host ''; $problems | ForEach-Object { Write-Fail $_ }
    exit $script:ExitCodes.Validation
}
Write-Ok 'Validation passed.'
exit 0
