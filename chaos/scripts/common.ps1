#requires -Version 7.0
<#
Shared helpers for the standalone chaos scripts (preflight / run / stop).
Dot-source: . "$PSScriptRoot/common.ps1"

Design rules
  * Every kubectl call is pinned with --context <cluster>; nothing is executed against a kube context whose
    name differs from the expected cluster name.
  * Every az call is pinned with --subscription <EXPECTED_SUBSCRIPTION_ID>.
  * Read-only unless a function says otherwise.
#>
Set-StrictMode -Version Latest

$script:ChaosRoot = Split-Path -Parent $PSScriptRoot
$script:StateDir = Join-Path $script:ChaosRoot '.state'
$script:StateFile = Join-Path $script:StateDir 'run.json'
$script:ChaosApiVersion = '2023-11-01'   # Microsoft.Chaos classic experiments API used by experiments/vmss-shutdown.bicep

function Get-Setting {
    param([string]$Value, [string]$EnvName, [string]$Default = '')
    if ($Value) { return $Value }
    $e = [Environment]::GetEnvironmentVariable($EnvName)
    if ($e) { return $e }
    return $Default
}

function New-Check {
    param([string]$Id, [string]$Label, [bool]$Ok, [string]$Detail = '', [bool]$Warning = $false)
    [pscustomobject]@{ id = $Id; label = $Label; ok = $Ok; warning = $Warning; detail = $Detail }
}

function Get-Prop {
    # Strict-mode safe property read (returns $null when the property does not exist).
    param($Object, [string]$Name)
    if ($null -eq $Object) { return $null }
    $p = $Object.PSObject.Properties[$Name]
    if ($p) { return $p.Value }
    return $null
}

function Invoke-Kube {
    # Simple function on purpose: kubectl flags such as -n / -o must land in $args, not bind to parameters.
    param($Context)
    & kubectl --context $Context @args 2>&1
}

function Get-KubeJson {
    param([string]$Context, [string[]]$KubeArgs)
    $out = Invoke-Kube -Context $Context @KubeArgs -o json
    if ($LASTEXITCODE -ne 0) { throw "kubectl $($KubeArgs -join ' ') failed: $($out -join ' ')" }
    ($out -join "`n") | ConvertFrom-Json -Depth 50
}

function Get-NodeReady {
    param($Node)
    $c = @($Node.status.conditions | Where-Object { $_.type -eq 'Ready' })
    return ($c.Count -gt 0 -and $c[0].status -eq 'True')
}

function Get-NodeVmssInfo {
    # providerID: azure:///subscriptions/<id>/resourceGroups/<rg>/providers/Microsoft.Compute/virtualMachineScaleSets/<vmss>/virtualMachines/<n>
    param($Node)
    $pid_ = [string]$Node.spec.providerID
    if ($pid_ -match '/resourceGroups/([^/]+)/providers/Microsoft\.Compute/virtualMachineScaleSets/([^/]+)/virtualMachines/(\d+)') {
        return [pscustomobject]@{ resourceGroup = $Matches[1]; vmss = $Matches[2]; instanceId = $Matches[3]; providerId = $pid_ }
    }
    return [pscustomobject]@{ resourceGroup = $null; vmss = $null; instanceId = $null; providerId = $pid_ }
}

function Invoke-Preflight {
    <#
    Runs the contract section 6 safety checks. Returns @{ ok; checks; node; vmss; ... }.
    Read-only: az account show / az aks show / az rest GET (experiment) and kubectl get.
    #>
    param(
        [Parameter(Mandatory)][string]$ClusterName,
        [Parameter(Mandatory)][string]$ResourceGroup,
        [Parameter(Mandatory)][string]$TargetNode,
        [string]$ExpectedSubscriptionId,
        [ValidateSet('pod_failure', 'cordon_drain', 'node_kubelet_stop', 'chaos_vmss_shutdown')][string]$Scenario = 'chaos_vmss_shutdown',
        [string]$ExperimentName,
        [string]$ExperimentResourceGroup,
        [int]$MinReadyNodes = 3,
        [switch]$SkipAzure
    )
    $checks = [System.Collections.Generic.List[object]]::new()
    $ctx = [ordered]@{ node = $null; vmss = $null; instanceId = $null; zone = $null; nodeResourceGroup = $null }

    # 1. subscription
    if ($SkipAzure) {
        $checks.Add((New-Check 'subscription' 'az subscription equals EXPECTED_SUBSCRIPTION_ID' $false 'skipped (-SkipAzure) - NOT verified'))
    }
    elseif (-not $ExpectedSubscriptionId) {
        $checks.Add((New-Check 'subscription' 'az subscription equals EXPECTED_SUBSCRIPTION_ID' $false 'EXPECTED_SUBSCRIPTION_ID is not set (env or -ExpectedSubscriptionId)'))
    }
    else {
        $sub = (& az account show --query id -o tsv 2>$null)
        if ($LASTEXITCODE -ne 0 -or -not $sub) {
            $checks.Add((New-Check 'subscription' 'az subscription equals EXPECTED_SUBSCRIPTION_ID' $false 'not logged in to az (az login)'))
        }
        else {
            $sub = $sub.Trim()
            $checks.Add((New-Check 'subscription' 'az subscription equals EXPECTED_SUBSCRIPTION_ID' ($sub -ieq $ExpectedSubscriptionId) "active=$sub"))
        }
    }

    # 2. single target node
    $single = ($TargetNode -match '^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$') -and ($TargetNode -notmatch '[,\s*]')
    $checks.Add((New-Check 'single-node' 'exactly one target node specified' $single "targetNode='$TargetNode'"))

    # 3. kube context == cluster name. Without this nothing else touches kubectl.
    $current = (& kubectl config current-context 2>$null)
    $ctxOk = ($LASTEXITCODE -eq 0) -and ($current -eq $ClusterName)
    $checks.Add((New-Check 'kube-context' 'kubectl context equals expected cluster name' $ctxOk "current='$current' expected='$ClusterName'"))

    # 4. AKS cluster in the expected subscription
    $nodeRg = $null
    if (-not $SkipAzure -and $ExpectedSubscriptionId -and $checks[0].ok) {
        $aks = & az aks show -g $ResourceGroup -n $ClusterName --subscription $ExpectedSubscriptionId --query '{rg:nodeResourceGroup,state:provisioningState}' -o json 2>$null | ConvertFrom-Json
        if ($LASTEXITCODE -eq 0 -and $aks) {
            $nodeRg = $aks.rg
            $ctx.nodeResourceGroup = $nodeRg
            $checks.Add((New-Check 'aks-cluster' 'AKS cluster exists and is Succeeded' ($aks.state -eq 'Succeeded') "provisioningState=$($aks.state) nodeResourceGroup=$nodeRg"))
        }
        else {
            $checks.Add((New-Check 'aks-cluster' 'AKS cluster exists and is Succeeded' $false "az aks show failed for $ResourceGroup/$ClusterName"))
        }
    }
    else {
        $checks.Add((New-Check 'aks-cluster' 'AKS cluster exists and is Succeeded' $false 'not evaluated (subscription check failed or skipped)'))
    }

    if (-not $ctxOk) {
        foreach ($c in @(
                @('node-in-cluster', 'target node belongs to this cluster (providerID in MC_ resource group)'),
                @('ready-nodes', ">= $MinReadyNodes Ready nodes"),
                @('node-state', 'target node Ready and not cordoned'),
                @('scenario-b', 'scenario B available == desired and PDB allows a disruption'),
                @('tools-pods', 'target node hosts no aks-demo-tools pod'),
                @('no-other-run', 'no other experiment running'))) {
            $checks.Add((New-Check $c[0] $c[1] $false 'not evaluated: kubectl context mismatch (refusing to query any other cluster)'))
        }
    }
    else {
        $nodes = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'nodes')
        $node = @($nodes.items | Where-Object { $_.metadata.name -eq $TargetNode }) | Select-Object -First 1
        if (-not $node) {
            $checks.Add((New-Check 'node-in-cluster' 'target node belongs to this cluster (providerID in MC_ resource group)' $false "node '$TargetNode' not found"))
        }
        else {
            $info = Get-NodeVmssInfo $node
            $zoneLabel = [string](Get-Prop $node.metadata.labels 'topology.kubernetes.io/zone')
            $ctx.node = $node.metadata.name; $ctx.vmss = $info.vmss; $ctx.instanceId = $info.instanceId
            $ctx.zone = if ($zoneLabel -match '-(\d)$') { $Matches[1] } else { '' }
            $rgOk = [bool]$info.resourceGroup -and [bool]$nodeRg -and ($info.resourceGroup -ieq $nodeRg)
            $checks.Add((New-Check 'node-in-cluster' 'target node belongs to this cluster (providerID in MC_ resource group)' $rgOk "providerID resourceGroup=$($info.resourceGroup) vmss=$($info.vmss) instance=$($info.instanceId) expected=$nodeRg"))

            $ready = Get-NodeReady $node
            $cordoned = [bool](Get-Prop $node.spec 'unschedulable')
            $checks.Add((New-Check 'node-state' 'target node Ready and not cordoned' ($ready -and -not $cordoned) "ready=$ready unschedulable=$cordoned"))

            # chaos_vmss_shutdown with a zone filter must hit exactly one node.
            if ($Scenario -eq 'chaos_vmss_shutdown') {
                $pool = [string](Get-Prop $node.metadata.labels 'agentpool')
                $inZone = @($nodes.items | Where-Object {
                        (Get-Prop $_.metadata.labels 'agentpool') -eq $pool -and (Get-Prop $_.metadata.labels 'topology.kubernetes.io/zone') -eq $zoneLabel })
                $checks.Add((New-Check 'one-node-in-zone' 'zone-filtered VMSS shutdown would affect exactly one node' ($inZone.Count -eq 1) "nodes in pool '$pool' zone '$zoneLabel': $($inZone.Count)"))
            }
        }

        $readyCount = @($nodes.items | Where-Object { Get-NodeReady $_ }).Count
        $checks.Add((New-Check 'ready-nodes' ">= $MinReadyNodes Ready nodes" ($readyCount -ge $MinReadyNodes) "ready=$readyCount total=$(@($nodes.items).Count)"))

        # scenario B healthy
        try {
            $dep = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'deployment', 'demo-app', '-n', 'aks-demo-b')
            $desired = [int]$dep.spec.replicas
            $avail = if ($dep.status.PSObject.Properties['availableReplicas']) { [int]$dep.status.availableReplicas } else { 0 }
            $pdb = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'pdb', 'demo-app', '-n', 'aks-demo-b')
            $allowed = [int]$pdb.status.disruptionsAllowed
            $ok = ($desired -gt 0 -and $avail -eq $desired -and $allowed -ge 1)
            $checks.Add((New-Check 'scenario-b' 'scenario B available == desired and PDB allows a disruption' $ok "desired=$desired available=$avail pdbDisruptionsAllowed=$allowed"))
        }
        catch {
            $checks.Add((New-Check 'scenario-b' 'scenario B available == desired and PDB allows a disruption' $false "$($_.Exception.Message)"))
        }

        # tools pods must not be on the target node
        try {
            $tools = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'pods', '-n', 'aks-demo-tools')
            $onNode = @($tools.items | Where-Object { $_.spec.nodeName -eq $TargetNode } | ForEach-Object { $_.metadata.name })
            $checks.Add((New-Check 'tools-pods' 'target node hosts no aks-demo-tools pod' ($onNode.Count -eq 0) ($onNode.Count -eq 0 ? 'none' : "found: $($onNode -join ', ')")))
        }
        catch {
            $checks.Add((New-Check 'tools-pods' 'target node hosts no aks-demo-tools pod' $false "$($_.Exception.Message)"))
        }

        # no other experiment (local state file + leftover chaos pods)
        $leftover = @()
        try { $leftover = @((Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'pods', '-n', 'aks-demo-chaos')).items) } catch { $leftover = @() }
        $running = (Test-Path $script:StateFile) -or $leftover.Count -gt 0
        $checks.Add((New-Check 'no-other-run' 'no other experiment running' (-not $running) $(if ($running) { "state file or aks-demo-chaos pods present (run stop-experiment.ps1)" } else { 'none' })))
    }

    # Chaos Studio experiment wiring
    if ($Scenario -eq 'chaos_vmss_shutdown') {
        if ($SkipAzure -or -not $ExperimentName -or -not $ExpectedSubscriptionId -or -not $checks[0].ok) {
            $checks.Add((New-Check 'experiment' 'Chaos Studio experiment exists and targets this node VMSS/zone' $false 'not evaluated (needs -ExperimentName, az login, subscription check)'))
        }
        else {
            $uri = "https://management.azure.com/subscriptions/$ExpectedSubscriptionId/resourceGroups/$ExperimentResourceGroup/providers/Microsoft.Chaos/experiments/${ExperimentName}?api-version=$script:ChaosApiVersion"
            $exp = & az rest --method get --uri $uri -o json 2>$null | ConvertFrom-Json
            if ($LASTEXITCODE -ne 0 -or -not $exp) {
                $checks.Add((New-Check 'experiment' 'Chaos Studio experiment exists and targets this node VMSS/zone' $false "experiment '$ExperimentName' not found in $ExperimentResourceGroup (deploy chaos/experiments/vmss-shutdown.bicep first)"))
            }
            else {
                $sel = $exp.properties.selectors[0]
                $targetId = [string]$sel.targets[0].id
                $action = $exp.properties.steps[0].branches[0].actions[0]
                $vmssMatch = $ctx.vmss -and ($targetId -match [regex]::Escape("/virtualMachineScaleSets/$($ctx.vmss)/"))
                $zones = @(); if ($sel.PSObject.Properties['filter'] -and $sel.filter) { $zones = @($sel.filter.parameters.zones) }
                $isV2 = [string]$action.name -like '*shutdown/2.0'
                $selOk = if ($isV2) { $zones.Count -eq 1 -and $zones[0] -eq $ctx.zone } else {
                    $inst = @($action.parameters | Where-Object { $_.key -eq 'instances' } | ForEach-Object { $_.value })
                    $inst.Count -eq 1 -and ($inst[0] -match "\b$($ctx.instanceId)\b") -and (@($inst[0] | ConvertFrom-Json).Count -eq 1)
                }
                $dur = [string]$action.duration
                $checks.Add((New-Check 'experiment' 'Chaos Studio experiment exists and targets this node VMSS/zone' ($vmssMatch -and $selOk) "target=$targetId fault=$($action.name) zones=$($zones -join ',') duration=$dur nodeZone=$($ctx.zone)"))
            }
        }
        $checks.Add((New-Check 'auto-repair-note' 'NOTE: VM shutdown adds the node.cloudprovider.kubernetes.io/shutdown taint (documented auto-repair exclusion)' $true 'resilience test only; will NOT demonstrate native auto-repair' $true))
    }
    if ($Scenario -eq 'node_kubelet_stop') {
        $checks.Add((New-Check 'experimental' 'NOTE: kubelet stop is EXPERIMENTAL (not a Microsoft-documented fault) and opt-in' $true 'see chaos/README.md risks' $true))
    }

    $hardFail = @($checks | Where-Object { -not $_.ok })
    [pscustomobject]@{
        ok        = ($hardFail.Count -eq 0)
        checks    = $checks
        context   = [pscustomobject]$ctx
        scenario  = $Scenario
        cluster   = $ClusterName
        checkedAt = (Get-Date).ToUniversalTime().ToString('o')
    }
}

function Write-PreflightReport {
    param($Result)
    foreach ($c in $Result.checks) {
        $mark = if ($c.warning) { 'WARN' } elseif ($c.ok) { ' OK ' } else { 'FAIL' }
        $color = if ($c.warning) { 'Yellow' } elseif ($c.ok) { 'Green' } else { 'Red' }
        Write-Host ("[{0}] {1}" -f $mark, $c.label) -ForegroundColor $color
        if ($c.detail) { Write-Host ("       {0}" -f $c.detail) -ForegroundColor DarkGray }
    }
    if ($Result.ok) { Write-Host 'Preflight: all checks passed.' -ForegroundColor Green }
    else { Write-Host 'Preflight: FAILED - nothing will be started.' -ForegroundColor Red }
}

function Save-State {
    param([hashtable]$State)
    New-Item -ItemType Directory -Force -Path $script:StateDir | Out-Null
    $State | ConvertTo-Json -Depth 10 | Set-Content -Path $script:StateFile -Encoding utf8
}

function Get-State {
    if (Test-Path $script:StateFile) { return Get-Content $script:StateFile -Raw | ConvertFrom-Json -Depth 10 }
    return $null
}

function Invoke-Rollback {
    <#
    Emergency stop / rollback. Idempotent; safe to run when nothing is active.
      1. cancel the Chaos Studio experiment (restarts the VMSS instance) if one was started
      2. uncordon the target node
      3. restore scenario B / loadgen replicas recorded at start
      4. delete chaos pods and run the kubelet recovery pod (works only once kubelet is back; see README)
    #>
    param(
        [Parameter(Mandatory)][string]$ClusterName,
        [string]$TargetNode,
        [string]$ExpectedSubscriptionId,
        [string]$ExperimentName,
        [string]$ExperimentResourceGroup,
        [switch]$WhatIf
    )
    $state = Get-State
    if (-not $TargetNode -and $state) { $TargetNode = $state.node }
    if (-not $ExperimentName -and $state -and $state.PSObject.Properties['experimentName']) { $ExperimentName = $state.experimentName }
    if (-not $ExperimentResourceGroup -and $state -and $state.PSObject.Properties['experimentResourceGroup']) { $ExperimentResourceGroup = $state.experimentResourceGroup }
    $log = [System.Collections.Generic.List[string]]::new()
    $do = { param($msg, [scriptblock]$act) $log.Add($msg); Write-Host "  - $msg"; if (-not $WhatIf) { & $act } }

    if ($ExperimentName -and $ExperimentResourceGroup -and $ExpectedSubscriptionId -and (-not $state -or $state.scenario -eq 'chaos_vmss_shutdown')) {
        $uri = "https://management.azure.com/subscriptions/$ExpectedSubscriptionId/resourceGroups/$ExperimentResourceGroup/providers/Microsoft.Chaos/experiments/$ExperimentName/cancel?api-version=$script:ChaosApiVersion"
        & $do "cancel Chaos Studio experiment $ExperimentName (restarts the shut down VM)" { & az rest --method post --uri $uri -o none 2>&1 | Out-Null }
    }

    $current = (& kubectl config current-context 2>$null)
    if ($current -ne $ClusterName) {
        Write-Warning "kubectl context '$current' != '$ClusterName': skipping all Kubernetes rollback steps (never touching another cluster)."
        return $false
    }

    if ($TargetNode) {
        & $do "uncordon node $TargetNode" { Invoke-Kube -Context $ClusterName uncordon $TargetNode | Out-Null }
    }
    if ($state -and $state.PSObject.Properties['originalReplicas']) {
        foreach ($p in $state.originalReplicas.PSObject.Properties) {
            $ns, $name = $p.Name -split '/'
            & $do "restore $($p.Name) replicas to $($p.Value)" { Invoke-Kube -Context $ClusterName scale deployment $name -n $ns --replicas $p.Value | Out-Null }
        }
    }
    & $do 'delete chaos pods in aks-demo-chaos' { Invoke-Kube -Context $ClusterName delete pods --all -n aks-demo-chaos --ignore-not-found --wait=false | Out-Null }

    if ($state -and $state.scenario -eq 'node_kubelet_stop' -and $TargetNode) {
        & $do "start kubelet on $TargetNode via recovery pod (only schedulable once kubelet is up; the systemd timer created at start is the primary safety net)" {
            $yaml = New-KubeletPodYaml -Name 'kubelet-recovery' -Node $TargetNode -Image $state.image -Command 'systemctl start kubelet; systemctl stop chaos-kubelet-restore.timer 2>/dev/null; echo recovered'
            $yaml | & kubectl --context $ClusterName apply -f - | Out-Null
        }
    }
    if (-not $WhatIf -and (Test-Path $script:StateFile)) { Remove-Item $script:StateFile -Force }
    return $true
}

function New-KubeletPodYaml {
    # Privileged, node-pinned pod in the dedicated aks-demo-chaos namespace (the only privileged namespace).
    param([string]$Name, [string]$Node, [string]$Image, [string]$Command)
    @"
apiVersion: v1
kind: Pod
metadata:
  name: $Name
  namespace: aks-demo-chaos
  labels:
    app.kubernetes.io/part-of: aks-node-auto-repair-demo
    app: chaos-kubelet
spec:
  nodeName: $Node
  restartPolicy: Never
  hostPID: true
  tolerations:
    - operator: Exists
  containers:
    - name: run
      image: $Image
      command: ["chroot", "/host", "/bin/sh", "-c", "$Command"]
      securityContext:
        privileged: true
      volumeMounts:
        - name: host
          mountPath: /host
  volumes:
    - name: host
      hostPath:
        path: /
"@
}
