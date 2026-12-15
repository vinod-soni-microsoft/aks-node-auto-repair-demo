#requires -Version 7.0
# Offline test of the preflight logic: `kubectl` and `az` are replaced by in-memory fakes, so no cluster or
# Azure call is made. Run: pwsh -NoProfile -File chaos/scripts/test-preflight.mock.ps1   (exit 0 = pass)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/common.ps1"

$script:sub = '00000000-0000-0000-0000-000000000001'
$script:toolsOnNode = $false
$script:notReady = 0
$script:pdbAllowed = 1
$script:context = 'aks-demo'

function New-FakeNode($i, $zone, $ready = $true) {
    @{
        metadata = @{ name = "node$i"; labels = @{ agentpool = 'nodepool1'; 'topology.kubernetes.io/zone' = "eastus2-$zone" } }
        spec     = @{ providerID = "azure:///subscriptions/$script:sub/resourceGroups/MC_rg_aks-demo_eastus2/providers/Microsoft.Compute/virtualMachineScaleSets/aks-nodepool1-123-vmss/virtualMachines/$i" }
        status   = @{ conditions = @(@{ type = 'Ready'; status = $(if ($ready) { 'True' } else { 'False' }) }) }
    }
}

function kubectl {
    $global:LASTEXITCODE = 0
    $a = $args -join ' '
    if ($a -eq 'config current-context') { return $script:context }
    switch -Regex ($a) {
        'get nodes' {
            $items = @((New-FakeNode 0 1 ($script:notReady -lt 1)), (New-FakeNode 1 2 ($script:notReady -lt 2)), (New-FakeNode 2 3 ($script:notReady -lt 3)))
            return (@{ items = $items } | ConvertTo-Json -Depth 10)
        }
        'get node node0' { return (New-FakeNode 0 1 | ConvertTo-Json -Depth 10) }
        'get deployment demo-app -n aks-demo-b' { return (@{ spec = @{ replicas = 3 }; status = @{ availableReplicas = 3 } } | ConvertTo-Json) }
        'get pdb demo-app' { return (@{ status = @{ disruptionsAllowed = $script:pdbAllowed } } | ConvertTo-Json) }
        'get pods -n aks-demo-tools' {
            $n = if ($script:toolsOnNode) { 'node0' } else { 'node2' }
            return (@{ items = @(@{ metadata = @{ name = 'loadgen-1' }; spec = @{ nodeName = $n } }) } | ConvertTo-Json -Depth 6)
        }
        'get pods -n aks-demo-chaos' { return (@{ items = @() } | ConvertTo-Json) }
        default { $global:LASTEXITCODE = 1; return "unexpected kubectl call: $a" }
    }
}

function az {
    $global:LASTEXITCODE = 0
    $a = $args -join ' '
    switch -Regex ($a) {
        '^account show' { return $script:sub }
        '^aks show' { return '{"rg":"MC_rg_aks-demo_eastus2","state":"Succeeded"}' }
        '^rest --method get' {
            return (@{ properties = @{
                        selectors = @(@{ targets = @(@{ id = '/subscriptions/x/resourceGroups/MC_rg_aks-demo_eastus2/providers/Microsoft.Compute/virtualMachineScaleSets/aks-nodepool1-123-vmss/providers/Microsoft.Chaos/targets/Microsoft-VirtualMachineScaleSet' }); filter = @{ parameters = @{ zones = @('1') } } })
                        steps     = @(@{ branches = @(@{ actions = @(@{ name = 'urn:csci:microsoft:virtualMachineScaleSet:shutdown/2.0'; duration = 'PT10M'; parameters = @() }) }) })
                    } } | ConvertTo-Json -Depth 12)
        }
        default { $global:LASTEXITCODE = 1; return "unexpected az call: $a" }
    }
}

$failures = 0
function Assert($name, $cond) { if ($cond) { Write-Host "PASS $name" -ForegroundColor Green } else { Write-Host "FAIL $name" -ForegroundColor Red; $script:failures++ } }
function Run($scenario = 'chaos_vmss_shutdown', $node = 'node0') {
    Invoke-Preflight -ClusterName 'aks-demo' -ResourceGroup 'rg' -TargetNode $node -ExpectedSubscriptionId $script:sub `
        -Scenario $scenario -ExperimentName 'exp' -ExperimentResourceGroup 'rg'
}
function Failed($r) { @($r.checks | Where-Object { -not $_.ok } | ForEach-Object id) }

$r = Run
Assert 'happy path passes all checks' ($r.ok)
Assert 'shutdown scenario emits auto-repair warning' (@($r.checks | Where-Object { $_.warning }).Count -eq 1)

$script:toolsOnNode = $true; $r = Run; $script:toolsOnNode = $false
Assert 'tools pod on target node blocks' ((Failed $r) -contains 'tools-pods')

$script:notReady = 1; $r = Run 'cordon_drain' 'node1'; $script:notReady = 0
Assert 'fewer than 3 Ready nodes blocks' ((Failed $r) -contains 'ready-nodes')

$script:pdbAllowed = 0; $r = Run; $script:pdbAllowed = 0 + 1
Assert 'PDB allowing no disruption blocks' ((Failed $r) -contains 'scenario-b')

$r = Run 'chaos_vmss_shutdown' 'node1'
Assert 'experiment zone filter not matching the node blocks' ((Failed $r) -contains 'experiment')

$r = Run 'chaos_vmss_shutdown' 'node0,node1'
Assert 'multiple nodes rejected' ((Failed $r) -contains 'single-node')

$script:context = 'docker-desktop'; $r = Run
Assert 'wrong kube context blocks and skips cluster queries' ((Failed $r) -contains 'kube-context' -and (Failed $r) -contains 'ready-nodes')
$script:context = 'aks-demo'

$wrongSub = Invoke-Preflight -ClusterName 'aks-demo' -ResourceGroup 'rg' -TargetNode node0 -ExpectedSubscriptionId '11111111-1111-1111-1111-111111111111' -Scenario cordon_drain
Assert 'wrong subscription blocks' ((Failed $wrongSub) -contains 'subscription')

if ($failures) { Write-Host "$failures test(s) failed" -ForegroundColor Red; exit 1 }
Write-Host 'All preflight mock tests passed' -ForegroundColor Green
