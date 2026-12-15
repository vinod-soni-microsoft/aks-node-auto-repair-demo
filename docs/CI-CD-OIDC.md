# CI/CD with GitHub Actions (OIDC)

Workflows in `.github/workflows`: `ci.yml` (tests, lint, bicep build), `deploy-infra.yml` (what-if/deploy), `deploy-apps.yml`
(build, push, deploy, validate), `cleanup.yml` (typed confirmation). Deployment workflows are **manual (`workflow_dispatch`)** and use
a GitHub Environment named `demo-azure` - add required reviewers there for an approval gate.

**Nothing is published or federated automatically.** After you decide to publish the repo, configure OIDC yourself:

```powershell
$app = az ad app create --display-name gh-aks-autorepair-demo --query appId -o tsv
az ad sp create --id $app
# federated credential for the environment (replace owner/repo)
az ad app federated-credential create --id $app --parameters '{"name":"demo-azure","issuer":"https://token.actions.githubusercontent.com","subject":"repo:<owner>/<repo>:environment:demo-azure","audiences":["api://AzureADTokenExchange"]}'
# least privilege: Contributor on the demo resource group (create it first) + User Access Administrator only if the infra workflow assigns roles
az role assignment create --assignee $app --role Contributor --scope /subscriptions/<id>/resourceGroups/rg-aks-autorepair-demo
```

Then set repository **variables** (not secrets): `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_SUBSCRIPTION_NAME`, `AZ_RESOURCE_GROUP`.
The infra workflow creates the resource group at subscription scope, so it needs rights at subscription level for the first deployment
(or pre-create the resource group and reduce the identity to resource-group scope).
