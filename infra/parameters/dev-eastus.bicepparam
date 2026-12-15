using '../main.bicep'

// Alternative region: eastus. Create the resource group in eastus first.
// Verify Standard_D2s_v5 + zones 1,2,3 availability and vCPU quota before deploying:
//   az vm list-skus -l eastus --size Standard_D2s_v5 --zone -o table   (Microsoft.Compute must be registered)
param location = 'eastus'
param expirationDate = readEnvironmentVariable('EXPIRATION_DATE', '')
param operatorPrincipalId = readEnvironmentVariable('OPERATOR_OBJECT_ID', '')
param alertEmailAddress = readEnvironmentVariable('ALERT_EMAIL', '')
