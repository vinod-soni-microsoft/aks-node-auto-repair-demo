<#
.SYNOPSIS  Entry point for an approved failure experiment. Delegates to chaos/scripts (dry-run unless -Execute).
.EXAMPLE   pwsh scripts/run-experiment.ps1 -Scenario pod_failure -TargetNode aks-nodepool1-...-vmss000001            # dry run
.EXAMPLE   pwsh scripts/run-experiment.ps1 -Scenario node_kubelet_stop -TargetNode <node> -Execute                  # disruptive, asks to confirm
#>
[CmdletBinding()] param([Parameter(Mandatory)][string]$Scenario, [Parameter(Mandatory)][string]$TargetNode, [switch]$Execute)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
Assert-DemoKubeContext $cfg
$script = Join-Path $script:RepoRoot 'chaos/scripts/run-experiment.ps1'
$p = @{ Scenario = $Scenario; TargetNode = $TargetNode }
if ($Execute) { $p.Execute = $true }
& $script @p
exit $LASTEXITCODE
