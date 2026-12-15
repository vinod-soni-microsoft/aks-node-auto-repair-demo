{{/* Selector labels (stable, used by Deployment/Service/PDB selectors). */}}
{{- define "aks-demo.selectorLabels" -}}
app: demo-app
scenario: {{ .scenario | quote }}
{{- end -}}

{{/* Full label set. Expects a dict with `scenario` and `root` (the chart's top-level context). */}}
{{- define "aks-demo.labels" -}}
{{ include "aks-demo.selectorLabels" . }}
app.kubernetes.io/name: demo-app
app.kubernetes.io/part-of: aks-node-auto-repair-demo
app.kubernetes.io/component: sample-app
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version | quote }}
{{- end -}}
