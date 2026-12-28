#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"
project=${PROJECT_ID:?Set PROJECT_ID}
export TF_VAR_region=${GCP_REGION:-europe-west1}
test -s terraform/terraform.tfstate || { echo "Missing deployment state. Stop here."; exit 1; }
command -v terraform >/dev/null
command -v uv >/dev/null
[[ "$(terraform -chdir=terraform output -raw repository)" == "$TF_VAR_region-docker.pkg.dev/$project/financial/agent" ]] || { echo "Project or region differs from deployment state."; exit 1; }
account=$(gcloud config get-value account)
billing=$(gcloud billing projects describe "$project" --format='value(billingAccountName)')
[[ "$billing" == billingAccounts/?* && "$account" == *@* ]] || { echo "Check the active Google account and project billing."; exit 1; }
export TF_VAR_email="$account"
export TF_VAR_billing="${billing#billingAccounts/}"
gcloud auth application-default print-access-token >/dev/null
terraform -chdir=terraform validate -no-color
if [[ "${1:-}" == --check ]]; then
  echo "Pairing prerequisites checked."
  exit 0
fi
[[ -t 0 ]] || { echo "Run this in an interactive terminal."; exit 1; }
exec uv run --frozen scripts/telegram.py "$project"
