<#
.SYNOPSIS  Streams AKS node-related Kubernetes events (including source aks-auto-repair) to the terminal. Read-only.
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
Assert-DemoKubeContext $cfg
Write-Step 'Watching node events (Ctrl+C to stop). aks-auto-repair events have SOURCE "aks-auto-repair".'
& kubectl get events -A --watch --field-selector involvedObject.kind=Node -o custom-columns='TIME:.lastTimestamp,TYPE:.type,REASON:.reason,NODE:.involvedObject.name,SOURCE:.source.component,MESSAGE:.message'
