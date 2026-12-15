using '../main.bicep'

// Primary region (contract): eastus2. Same as ../main.bicepparam but with the location explicit and
// a lower-cost, minimal-telemetry profile example (5 minute collection, Prometheus off).
param location = 'eastus2'
param expirationDate = readEnvironmentVariable('EXPIRATION_DATE', '')
param operatorPrincipalId = readEnvironmentVariable('OPERATOR_OBJECT_ID', '')
param alertEmailAddress = readEnvironmentVariable('ALERT_EMAIL', '')
param containerInsightsInterval = '5m'
param enablePrometheus = false
param logDailyQuotaGb = 1
