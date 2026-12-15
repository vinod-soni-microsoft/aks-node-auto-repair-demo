"""Generates aks-autorepair-workbook.json (Azure Workbook gallery template).

Usage:  python build-workbook.py
The queries mirror monitoring/kql/*.kql; the workbook applies the time range parameter itself
(timeContextFromParameter), so the queries contain no ago() filters.
"""
import json
import pathlib

READY = "Status matches regex @'(^|,)Ready(,|$)'"
LOADGEN = (
    "ContainerLogV2\n"
    "| where PodNamespace == 'aks-demo-tools' and PodName startswith 'loadgen'\n"
    "| where tostring(LogMessage) has 'loadgen_window'\n"
    "| extend m = parse_json(tostring(LogMessage))\n"
    "| where tostring(m.msg) == 'loadgen_window'\n"
    "| extend Target = tostring(m.target), Total = tolong(m.total), Success = tolong(m.success), "
    "Failed = tolong(m.failed), P95Ms = todouble(m.p95LatencyMs), AvgMs = todouble(m.avgLatencyMs)\n"
)

PANELS = [
    dict(
        title="Node health over time (Ready / NotReady node counts)",
        viz="timechart",
        query=(
            "KubeNodeInventory\n"
            f"| extend IsReady = {READY}\n"
            "| summarize ReadyNodes = dcountif(Computer, IsReady), NotReadyNodes = dcountif(Computer, not(IsReady)) "
            "by bin(TimeGenerated, {TimeRange:grain})\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="Latest node state",
        viz="table",
        query=(
            "KubeNodeInventory\n"
            "| summarize arg_max(TimeGenerated, Status, LastTransitionTimeReady, KubeletVersion) by Computer\n"
            f"| extend IsReady = {READY}\n"
            "| project Computer, Status, IsReady, LastTransitionTimeReady, LastSnapshot = TimeGenerated, KubeletVersion\n"
            "| order by Computer asc"
        ),
    ),
    dict(
        title="Node NotReady -> Ready recovery duration (node recovery, whatever the cause)",
        viz="table",
        query=(
            "KubeNodeInventory\n"
            f"| extend IsReady = {READY}\n"
            "| project TimeGenerated, Computer, IsReady, LastTransitionTimeReady\n"
            "| sort by Computer asc, TimeGenerated asc\n"
            "| extend PrevReady = iff(prev(Computer) == Computer, prev(IsReady), bool(null))\n"
            "| where isnotnull(PrevReady) and PrevReady != IsReady\n"
            "| extend Transition = iff(IsReady, 'Ready', 'NotReady'), TransitionTime = coalesce(LastTransitionTimeReady, TimeGenerated)\n"
            "| project Computer, Transition, TransitionTime\n"
            "| sort by Computer asc, TransitionTime asc\n"
            "| extend NextComputer = next(Computer), NextTransition = next(Transition), NextTime = next(TransitionTime)\n"
            "| where Transition == 'NotReady'\n"
            "| extend Recovered = NextComputer == Computer and NextTransition == 'Ready'\n"
            "| project Node = Computer, NotReadyAt = TransitionTime, ReadyAgainAt = iff(Recovered, NextTime, datetime(null)), "
            "Status = iff(Recovered, 'recovered', 'ongoing (or not yet observed)')\n"
            "| extend DurationSeconds = round(iff(Status == 'recovered', (ReadyAgainAt - NotReadyAt) / 1s, (now() - NotReadyAt) / 1s), 0)\n"
            "| order by NotReadyAt desc"
        ),
    ),
    dict(
        title="AKS node auto-repair events (reboot / reimage / redeploy) - empty until AKS really repairs a node",
        viz="table",
        query=(
            "KubeEvents\n"
            "| where Reason in ('NodeRebootStart', 'NodeRebootEnd', 'NodeRebootError', 'NodeReimageStart', 'NodeReimageEnd', "
            "'NodeReimageError', 'NodeRedeployStart', 'NodeRedeployEnd', 'NodeRedeployError')\n"
            "| extend IsAksAutoRepair = SourceComponent =~ 'aks-auto-repair'\n"
            "| summarize arg_max(TimeGenerated, LastSeen, Count, Message, SourceComponent, KubeEventType, IsAksAutoRepair) by Node = Name, Reason, FirstSeen\n"
            "| project EventTime = coalesce(FirstSeen, TimeGenerated), Node, Reason, KubeEventType, SourceComponent, IsAksAutoRepair, Count, Message\n"
            "| order by EventTime desc"
        ),
    ),
    dict(
        title="Repair action timeline (one row per action)",
        viz="table",
        query=(
            "KubeEvents\n"
            "| where Reason matches regex @'^Node(Reboot|Reimage|Redeploy)(Start|End|Error)$'\n"
            "| extend Action = case(Reason startswith 'NodeReboot', 'reboot', Reason startswith 'NodeReimage', 'reimage', 'redeploy')\n"
            "| extend Phase = case(Reason endswith 'Start', 'start', Reason endswith 'End', 'end', 'error')\n"
            "| extend EventTime = coalesce(FirstSeen, TimeGenerated)\n"
            "| project Node = Name, Action, Phase, EventTime\n"
            "| distinct *\n"
            "| sort by Node asc, EventTime asc, Phase desc\n"
            "| extend Step = row_cumsum(toint(Phase == 'start'), Node != prev(Node))\n"
            "| summarize Started = minif(EventTime, Phase == 'start'), Ended = minif(EventTime, Phase == 'end'), "
            "Errored = minif(EventTime, Phase == 'error') by Node, Step, Action\n"
            "| extend Outcome = case(isnotnull(Errored), 'error', isnotnull(Ended), 'succeeded', 'in progress / not observed')\n"
            "| extend Finished = coalesce(Ended, Errored)\n"
            "| extend DurationSeconds = iff(isnotnull(Started) and isnotnull(Finished), round((Finished - Started) / 1s, 0), real(null))\n"
            "| project Node, Step, Action, Started, Finished, Outcome, DurationSeconds\n"
            "| order by Node asc, Step asc"
        ),
    ),
    dict(
        title="Pod eviction / scheduling events in the demo namespaces",
        viz="table",
        query=(
            "KubeEvents\n"
            "| where Namespace in ('aks-demo-a', 'aks-demo-b')\n"
            "| where Reason in ('Evicted', 'TaintManagerEviction', 'EvictionThresholdMet', 'Killing', 'Scheduled', 'FailedScheduling', "
            "'FailedCreatePodSandBox', 'SuccessfulCreate', 'SuccessfulDelete', 'Preempting', 'Unhealthy')\n"
            "| summarize arg_max(TimeGenerated, Message, KubeEventType, Computer, Count) by Namespace, Pod = Name, Reason, FirstSeen\n"
            "| project EventTime = coalesce(FirstSeen, TimeGenerated), Namespace, Pod, Reason, KubeEventType, Node = Computer, Count, Message\n"
            "| order by EventTime desc"
        ),
    ),
    dict(
        title="Application availability % per target (from loadgen windows; gaps = no requests, never 100 %)",
        viz="timechart",
        query=(
            LOADGEN
            + "| summarize Total = sum(Total), Success = sum(Success) by Target, bin(TimeGenerated, {TimeRange:grain})\n"
            "| extend AvailabilityPct = iff(Total > 0, round(100.0 * Success / Total, 3), real(null))\n"
            "| project TimeGenerated, Target, AvailabilityPct\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="Failed requests per target",
        viz="barchart",
        query=(
            LOADGEN
            + "| summarize Failed = sum(Failed) by Target, bin(TimeGenerated, {TimeRange:grain})\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="p95 latency (ms) per target",
        viz="timechart",
        query=(
            LOADGEN
            + "| where Total > 0 and isnotnull(P95Ms)\n"
            "| summarize P95Ms = max(P95Ms) by Target, bin(TimeGenerated, {TimeRange:grain})\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="Node CPU % of allocatable",
        viz="timechart",
        query=(
            "Perf\n"
            "| where ObjectName == 'K8SNode' and CounterName in ('cpuUsageNanoCores', 'cpuAllocatableNanoCores')\n"
            "| summarize Used = avgif(CounterValue, CounterName == 'cpuUsageNanoCores'), "
            "Alloc = avgif(CounterValue, CounterName == 'cpuAllocatableNanoCores') by Computer, bin(TimeGenerated, {TimeRange:grain})\n"
            "| project TimeGenerated, Computer, CpuPct = round(100.0 * Used / Alloc, 1)\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="Node memory working set % of allocatable",
        viz="timechart",
        query=(
            "Perf\n"
            "| where ObjectName == 'K8SNode' and CounterName in ('memoryWorkingSetBytes', 'memoryAllocatableBytes')\n"
            "| summarize Used = avgif(CounterValue, CounterName == 'memoryWorkingSetBytes'), "
            "Alloc = avgif(CounterValue, CounterName == 'memoryAllocatableBytes') by Computer, bin(TimeGenerated, {TimeRange:grain})\n"
            "| project TimeGenerated, Computer, MemPct = round(100.0 * Used / Alloc, 1)\n"
            "| order by TimeGenerated asc"
        ),
    ),
    dict(
        title="Azure Activity (needs the optional subscription Activity Log export; otherwise empty)",
        viz="table",
        query=(
            "AzureActivity\n"
            "| where CategoryValue == 'Administrative'\n"
            "| where ResourceGroup in~ ('rg-aks-autorepair-demo', 'MC_rg-aks-autorepair-demo_aks-autorepair-demo_eastus2')\n"
            "| where OperationNameValue !endswith '/read'\n"
            "| project TimeGenerated, ResourceGroup, Resource, Operation = OperationNameValue, Status = ActivityStatusValue, Caller, CorrelationId\n"
            "| order by TimeGenerated desc"
        ),
    ),
]


def query_item(idx, panel):
    return {
        "type": 3,
        "content": {
            "version": "KqlItem/1.0",
            "query": panel["query"],
            "size": 1,
            "title": panel["title"],
            "timeContextFromParameter": "TimeRange",
            "queryType": 0,
            "resourceType": "microsoft.operationalinsights/workspaces",
            "crossComponentResources": ["{Workspace}"],
            "visualization": panel["viz"],
            "gridSettings": {"filter": True},
        },
        "name": f"query-{idx}",
    }


items = [
    {
        "type": 1,
        "content": {
            "json": (
                "## AKS node auto-repair demo - telemetry\n"
                "Data comes from Container Insights tables in Log Analytics (ingestion delay ~1-5 min). "
                "Auto-repair events appear only if AKS **actually** repaired a node (documented, best-effort behaviour, not an SLA); "
                "Normal-type events require the agent ConfigMap `collect_all_kube_events`. "
                "Availability is computed from the load generator's real counters and is blank when there is no traffic."
            )
        },
        "name": "intro",
    },
    {
        "type": 9,
        "content": {
            "version": "KqlParameterItem/1.0",
            "parameters": [
                {
                    "id": "7c0f5f1e-2c3a-4a0e-9f61-0a1b2c3d4e01",
                    "version": "KqlParameterItem/1.0",
                    "name": "TimeRange",
                    "label": "Time range",
                    "type": 4,
                    "isRequired": True,
                    "value": {"durationMs": 21600000},
                    "typeSettings": {
                        "selectableValues": [
                            {"durationMs": 3600000},
                            {"durationMs": 14400000},
                            {"durationMs": 21600000},
                            {"durationMs": 86400000},
                            {"durationMs": 604800000},
                        ],
                        "allowCustom": True,
                    },
                },
                {
                    "id": "7c0f5f1e-2c3a-4a0e-9f61-0a1b2c3d4e02",
                    "version": "KqlParameterItem/1.0",
                    "name": "Workspace",
                    "label": "Log Analytics workspace",
                    "type": 5,
                    "isRequired": True,
                    "query": (
                        "Resources\n| where type =~ 'microsoft.operationalinsights/workspaces'\n"
                        "| project value = id, label = name, selected = iff(name =~ 'log-aks-autorepair-demo', true, false)"
                    ),
                    "crossComponentResources": ["value::all"],
                    "typeSettings": {"additionalResourceOptions": ["value::1"], "showDefault": False},
                    "queryType": 1,
                    "resourceType": "microsoft.resourcegraph/resources",
                },
            ],
            "style": "pills",
            "queryType": 0,
            "resourceType": "microsoft.operationalinsights/workspaces",
        },
        "name": "parameters",
    },
]
items += [query_item(i, p) for i, p in enumerate(PANELS, start=1)]

workbook = {
    "version": "Notebook/1.0",
    "items": items,
    "isLocked": False,
    "fallbackResourceIds": [],
    "$schema": "https://github.com/Microsoft/Application-Insights-Workbooks/blob/master/schema/workbook.json",
}

out = pathlib.Path(__file__).with_name("aks-autorepair-workbook.json")
out.write_text(json.dumps(workbook, indent=2), encoding="utf-8")
print(f"wrote {out} ({len(PANELS)} query panels)")
