# Security policy

This is a demonstration project. Do not deploy it to production clusters.

* Never commit credentials, tokens, kubeconfig files or `.env`. They are git-ignored; automated tests scan the repo for secrets.
* Failure-injection capabilities are disabled by default and restricted to the dedicated demo subscription, resource group and cluster.
  See [docs/FAILURE-INJECTION-SAFETY.md](docs/FAILURE-INJECTION-SAFETY.md) and [docs/SECURITY-RBAC.md](docs/SECURITY-RBAC.md).
* Report vulnerabilities privately to the repository owner (Vinod Soni) rather than opening a public issue.
