"""Scanner policy and detection mappings.

Nothing in this file states whether a version is current or deprecated.
Those verdicts always come from live sources at scan time. This file only
holds team policy (how to turn live facts into a severity) and mappings that
tell the scanner which live source describes a detected component.
"""

# ---------------------------------------------------------------------------
# Severity policy for end-of-life (EOL) dates
# ---------------------------------------------------------------------------

# Already past EOL by more than this many days -> CRITICAL, otherwise HIGH.
EOL_CRITICAL_AFTER_DAYS = 365

# EOL is upcoming within N days -> severity.
EOL_UPCOMING_THRESHOLDS = [
    (90, "HIGH"),
    (180, "MEDIUM"),
    (365, "LOW"),
]

# ---------------------------------------------------------------------------
# Severity policy for "version lag" (pinned version behind latest release)
# ---------------------------------------------------------------------------

# Terraform providers / Azure CLI: minor versions behind latest within same major.
MINOR_LAG_MEDIUM = 15
MINOR_LAG_LOW = 5

# A newer major version exists than the pinned / allowed one.
MAJOR_BEHIND_SEVERITY = "MEDIUM"

# GitHub Actions major versions behind latest.
ACTION_MAJOR_LAG_MEDIUM = 2
ACTION_MAJOR_LAG_LOW = 1

# Severity cap for findings that only come from example files (examples/*.tfvars).
EXAMPLES_MAX_SEVERITY = "LOW"

# kubectl is supported within +/- this many minor versions of the cluster.
KUBECTL_MAX_SKEW = 1

# ---------------------------------------------------------------------------
# Detection mappings (component -> live lifecycle source)
# ---------------------------------------------------------------------------

# Container image name -> endoflife.date product.
IMAGE_TO_EOL_PRODUCT = {
    "hashicorp/terraform": "terraform",
    "golang": "go",
    "python": "python",
    "node": "nodejs",
    "ubuntu": "ubuntu",
    "alpine": "alpine",
    "debian": "debian",
    "postgres": "postgresql",
    "nginx": "nginx",
    "redis": "redis",
    "bitnami/kubectl": "kubernetes",
}

# Container image name -> GitHub repo whose releases represent the latest version
# (used for tools that have no EOL calendar, only a release stream).
IMAGE_TO_GITHUB_RELEASES = {
    "mcr.microsoft.com/azure-cli": "Azure/azure-cli",
}

# Dockerfile ARG name -> endoflife.date product or GitHub release stream.
ARG_TO_EOL_PRODUCT = {
    "TERRAFORM_VERSION": "terraform",
    "KUBECTL_VERSION": "kubernetes",
    "GO_VERSION": "go",
    "GOLANG_VERSION": "go",
    "PYTHON_VERSION": "python",
    "NODE_VERSION": "nodejs",
}
ARG_TO_GITHUB_RELEASES = {
    "AZURECLI_VERSION": "Azure/azure-cli",
    "AZURE_CLI_VERSION": "Azure/azure-cli",
    "HELM_VERSION": "helm/helm",
}

# GitHub Actions JavaScript runtimes (action.yml `runs.using`) -> nodejs cycle.
NODE_RUNTIME_PREFIX = "node"

# endoflife.date product used for AKS Kubernetes versions.
AKS_EOL_PRODUCT = "azure-kubernetes-service"

# Human-readable pages for each endoflife.date product.
EOL_PAGE_URL = "https://endoflife.date/{product}"
