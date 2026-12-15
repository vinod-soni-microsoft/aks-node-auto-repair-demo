// Fails the deployment early (parameter constraint violation) if required tags are missing or the
// ExpirationDate is not 10 characters (yyyy-MM-dd). The Bicep toolchain used here has no
// assert/validate decorator, so the checks are expressed as parameter constraints.

@description('Number of the 5 required tag keys (Project, Environment, Owner, Purpose, CostCenter) present in commonTags. Must be 5.')
@minValue(5)
param presentRequiredTagCount int

@description('Effective ExpirationDate value (yyyy-MM-dd).')
@minLength(10)
@maxLength(10)
param expirationDate string

output verifiedExpirationDate string = expirationDate
output verifiedRequiredTagCount int = presentRequiredTagCount
