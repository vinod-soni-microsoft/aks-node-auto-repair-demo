using '../main.bicep'

// Alternative region: centralus. Create the resource group in centralus first.
// Verify Standard_D2s_v5 + zones 1,2,3 availability and vCPU quota before deploying.
param location = 'centralus'
param expirationDate = readEnvironmentVariable('EXPIRATION_DATE', '')
param operatorPrincipalId = readEnvironmentVariable('OPERATOR_OBJECT_ID', '')
param alertEmailAddress = readEnvironmentVariable('ALERT_EMAIL', '')
