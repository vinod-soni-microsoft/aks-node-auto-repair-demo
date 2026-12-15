using 'main.bicep'

// Demo defaults (region comes from the resource group, created by the deployment script as eastus2).
// The script exports EXPIRATION_DATE (yyyy-MM-dd, now + 7 days); empty = main.bicep computes now + 7 days.
param expirationDate = readEnvironmentVariable('EXPIRATION_DATE', '')

// Optional: object ID of the demo operator (az ad signed-in-user show --query id -o tsv).
param operatorPrincipalId = readEnvironmentVariable('OPERATOR_OBJECT_ID', '')

// Optional: e-mail for alert notifications.
param alertEmailAddress = readEnvironmentVariable('ALERT_EMAIL', '')

param enablePrometheus = true
param enableGrafana = false
param enableAutoscaler = false
param networkDataplane = 'cilium'
param networkPolicy = 'cilium'
param upgradeChannel = 'none'
param nodeOSUpgradeChannel = 'None'
