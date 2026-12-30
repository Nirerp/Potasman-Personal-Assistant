# Self-hosting on Google Cloud

Use a new dedicated project and Linux or WSL2. Cloud operations are billable. The templates have offline tests, including optional services. This guide still needs validation in a fresh live account. Stop at any unexpected IAM, replacement or deletion change.

## 1. Project and tools

Complete the [local setup](../README.md#quick-start). Install [gcloud](https://cloud.google.com/sdk/docs/install), [Docker with Buildx](https://docs.docker.com/build/install-buildx/), [Terraform 1.13.5](https://developer.hashicorp.com/terraform/install), jq and OpenSSL. Check with `gcloud version`, `docker info`, `docker buildx version`, `terraform version`, `jq --version` and `openssl version`. Use Bash from the repo root.

In [Google Cloud Console](https://console.cloud.google.com/projectcreate), create a new project and link a billing account under **Billing**. Record the project **ID**, billing account ID without the `billingAccounts/` prefix, and billing currency. Set an initial budget in Billing before provisioning. The operator needs permission to enable APIs, manage project IAM, service accounts, storage, databases, queues, registry, monitoring, Run services and billing budgets. Use your administrator account during bootstrap only. Review [billing permissions](https://cloud.google.com/billing/docs/how-to/budgets). Do not grant project-wide administrative roles to runtime identities.

## 2. Configuration

If you have not already copied the examples, run the following. Keep private inputs and state on encrypted storage. The pairing helper expects local state. Never upload plans, state, credentials or environment files to GitHub or CI.

```bash
umask 077
cp -n .env.example .env
cp -n terraform/terraform.tfvars.example terraform/terraform.tfvars
```

Edit both copies before continuing. Use the same project and region in both. Set `email` to the Google login that will own the portal and `operations_email` to a real address for monitoring. Choose a supported single region for all services. Firestore location is a long-term decision. Set `budget_currency` to the billing account currency and `budget_units` to a positive integer. Keep the first image tag `initial`. Leave optional features off. Source only your own reviewed shell file.

```bash
. ./.env
gcloud auth login
gcloud config set project "$PROJECT_ID"
gcloud auth application-default login
gcloud auth application-default set-quota-project "$PROJECT_ID"
gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)'
gcloud services enable --project="$PROJECT_ID" \
  serviceusage.googleapis.com cloudresourcemanager.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com run.googleapis.com artifactregistry.googleapis.com \
  firestore.googleapis.com storage.googleapis.com cloudtasks.googleapis.com \
  cloudscheduler.googleapis.com secretmanager.googleapis.com aiplatform.googleapis.com \
  logging.googleapis.com monitoring.googleapis.com cloudtrace.googleapis.com \
  billingbudgets.googleapis.com cloudbilling.googleapis.com iap.googleapis.com
terraform -chdir=terraform init -lockfile=readonly
terraform -chdir=terraform validate
terraform -chdir=terraform test
```

Expect billing enabled, valid configuration and three passing mock plans. If API activation is denied, check your account, organization policies and service usage permissions before going further. Do not set `GOOGLE_APPLICATION_CREDENTIALS` to a downloaded long-lived key.

## 3. Registry and image

The application needs a real image before Cloud Run can create the services. Target only the registry on this first run. Verify the planned project, region and repository before applying.

```bash
terraform -chdir=terraform plan -target=google_artifact_registry_repository.repo -out=registry.tfplan
terraform -chdir=terraform show registry.tfplan
# After reviewing the saved plan
terraform -chdir=terraform apply registry.tfplan
IMAGE="$GCP_REGION-docker.pkg.dev/$PROJECT_ID/financial/agent"
gcloud auth configure-docker "$GCP_REGION-docker.pkg.dev"
docker buildx build --platform linux/amd64 --load -t "$IMAGE:initial" .
bash scripts/ci/smoke.sh "$IMAGE:initial"
docker push "$IMAGE:initial"
gcloud artifacts docker images describe "$IMAGE:initial" --project="$PROJECT_ID"
```

Confirm the registry shows a digest. The API references a device secret even if you skip the iPhone integration. Generate it directly into Secret Manager once, with no trailing newline. If the name exists, stop and verify the project before changing anything.

```bash
set -o pipefail
printf 'Bearer %s' "$(openssl rand -hex 32)" | gcloud secrets create device-auth \
  --replication-policy=automatic --data-file=- --project="$PROJECT_ID"
```

## 4. Core services

Use this full review cycle now and after each subsequent change to your private variables. Inspect plans privately. They can contain identifiers. Never reuse an old saved plan after editing configuration.

```bash
terraform -chdir=terraform plan -out=review.tfplan
terraform -chdir=terraform show review.tfplan
# Only after reviewing the proposed resources and access
terraform -chdir=terraform apply review.tfplan
terraform -chdir=terraform output -json urls
make status
```

Expect three services with separate identities, a private bucket, Firestore, one task queue, a 15-minute scheduler, monitoring, tracing and a billing alert. Confirm your notification email if prompted. Only the webhook API permits anonymous network access at this stage. Its ingestion endpoints still require secrets. The worker accepts the task identity and the portal accepts the owner. Never make either public to resolve a 403.

```bash
URLS=$(terraform -chdir=terraform output -json urls)
curl -fsS "$(jq -r .api <<<"$URLS")/health"
for service in worker portal; do
  curl -s -o /dev/null -w '%{http_code}\n' "$(jq -r --arg s "$service" '.[$s]' <<<"$URLS")/"
done
make dashboard
```

Expect healthy API, anonymous denial on the private services and an authenticated portal through the local proxy at http://127.0.0.1:8800. Do not expose the proxy to the network. Confirm the serving revision receives traffic under Cloud Run. Verify the private bucket lifecycle rules before uploading files.

## 5. Telegram

Use a new bot from [BotFather](https://t.me/BotFather). Confirm the active gcloud account matches the owner. Do not set a conflicting `telegram_chat` in your tfvars. Run these from the root after the full apply.

```bash
. ./.env
bash scripts/pair-telegram.sh --check
bash scripts/pair-telegram.sh
```

The helper verifies the target against Terraform output, accepts the token without echoing it and checks for an existing webhook. Send its one-time command privately to the specified bot. The helper verifies the sender and chat match, stores the token and webhook secret in Secret Manager, and creates an ignored, owner-readable `terraform/owner.auto.tfvars.json`. Back it up securely. Review the interactive apply before accepting. The helper registers the API origin plus `/v1/webhooks/telegram` for messages and callbacks and drops pending updates on the new bot.

**Pairing recovery.** Fresh pairing stops if either Telegram secret already exists. If setup was interrupted, check the project, existing secret versions, Terraform state and service references. Restore the owner file from your private backup and finish any pending apply after review. If the webhook is missing, register it through the Bot API with the existing secret and endpoint above from a trusted environment. If ownership is uncertain, use a fresh project and bot. Never delete existing credentials to bypass this check.

Send `/start`, then `/help`. Check for a reply and successful delivery in the portal. A webhook HTTP 200 alone does not establish delivery. If setup stops after creating the owner file, inspect the state and webhook before restarting. Preserve owner identity. Do not overwrite an existing bot or rotate a working secret to test connectivity. For an exposed token, revoke it with BotFather, add a replacement secret version, redeploy the worker and verify webhook configuration privately.

## 6. Private dashboard

Keep `iap=false` and use `make dashboard` for IAM-only local access. For the browser URL on a phone, configure Identity-Aware Proxy on the portal service. Enable the IAP service identity. For an external account, create a Google Auth Platform web client, configure Branding and Audience, add the owner as a test user and register `https://iap.googleapis.com/v1/oauth/clientIds/<CLIENT_ID>:handleRedirect` with its actual client ID. Follow [Cloud Run IAP setup](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run#configure_a_custom_oauth_client) to attach the client to this service. Keep the client secret outside Git and Terraform.

Set `iap=true`, repeat section 4's full plan and verify the portal enables IAP, grants the IAP service agent invocation and grants the owner IAP access. Test the portal URL in a private window. It should request sign-in and reject unrelated accounts. Verify the owner can load the dashboard. If the signed audience check fails, return to IAM-only mode via a reviewed plan.

## 7. Google Workspace

This is optional for basic chat and finance. Reminders require household mode and the Workspace encryption key supplied by the configured OAuth image. Plain reminders work without a linked account. Morning briefings require Calendar access. The dashboard login and assistant grant use separate clients. First complete pairing and IAP, then set `multi_user_enabled=true` and apply a reviewed plan. No member is added automatically.

1. Create ignored `terraform/workspace.auto.tfvars.json` with the example below. Choose a globally unique **unused** project ID. Terraform creates a separate OAuth project. Your account needs project creation rights. Leave the callback image empty and repeat section 4. Check Gmail, Calendar and their MCP services, KMS, the request-log exclusion and the two empty secret containers. Ensure external sinks do not record callback URLs.
2. In the **new OAuth project**, open Google Auth Platform. Configure Branding, External audience and test users. Under Data Access select `openid`, `email`, and the scopes under `https://www.googleapis.com/auth/` named `gmail.modify`, `calendar.events`, `calendar.calendarlist.readonly` and `calendar.events.freebusy`. Review [Google scope requirements](https://developers.google.com/workspace/gmail/api/auth/scopes) and [OAuth testing and token expiry](https://developers.google.com/identity/protocols/oauth2#expiration). Testing grants may expire after seven days. Restricted scopes can require verification and a security assessment. Check obligations before processing real mail.
3. Create a web application OAuth client for an AI-powered agent. Leave JavaScript origins empty. Register exactly the URI returned by `terraform -chdir=terraform output -raw workspace_callback`. It ends in `/callback`. In the **application project**, use Secret Manager to add the client ID and secret as versions of `nexus-google-id` and `nexus-google-secret` respectively. Never commit the downloaded JSON.
4. Obtain the worker's serving revision under Cloud Run → Revisions. Verify it serves traffic and copy its complete image reference ending in `@sha256:<64 hex digits>`. Set `oauth_image` to that immutable reference and `workspace_rollout` to `owner` in the same JSON file. Review and apply. Check that only the callback service gains public browser invocation. Keep the worker and dashboard protected.
5. In Telegram try `/connect`, choose one service, authorize in an external browser, return to Telegram and complete the pairing. Check `/connections`. Choose whether to allow private AI processing. Test a read and cancel a preview. Set rollout to `family` only after validating consent and per-person isolation. To disable new access, select `off` while retaining the image.

```json
{
  "workspace_project": "your-unused-oauth-project-id",
  "workspace_rollout": "off",
  "oauth_image": ""
}
```

## 8. Configuration reference

| Setting | Source and use |
|---|---|
| `PROJECT_ID`, `GCP_REGION` | Operator shell from .env and matching Terraform project and region. Region defaults to europe-west1. |
| `DEPLOY_REPO` | Optional private owner/repo for pausing GitHub automation. Leave unset for manual deployments. |
| `project`, `billing`, `email`, `operations_email` | Required private tfvars from the project, billing account, owner and alert recipient. |
| `region`, `budget_currency`, `budget_units`, `image_tag` | Region, actual billing currency, monthly alert threshold and first pushed image tag. |
| `telegram_chat`, `iap`, `multi_user_enabled` | Pairing helper sets the owner. Sign-in and household flags start off. |
| `workspace_project`, `oauth_image`, `workspace_rollout` | Optional second project, image digest and audience from section 7. |
| `ROLE`, `BUCKET`, `TASK_SA`, `WORKER_URL`, `PORTAL_URL` | Terraform supplies service role, private storage, dispatch identity and internal URLs. |
| `LOCAL_PASSWORD`, `DEVICE_AUTH` | Locally generated password or API Secret Manager reference with Bearer prefix. |
| `TELEGRAM_SECRET`, `TELEGRAM_TOKEN`, `CHAT_ID` | Inbound webhook check, worker bot token and owner binding. |
| `GOOGLE_ROLLOUT`, `GOOGLE_KEY`, `GOOGLE_URL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Terraform derives audience, key and endpoint and mounts secrets on authorized services. |
| `PORTAL_EMAIL`, `IAP_AUDIENCE`, `IAM_ONLY` | Owner login and signed assertion configuration managed by Terraform. |
| `AI_ENABLED`, `MODEL_*` | Worker only. Set AI to 0 in the service template to disable AI calls. Use role-specific overrides such as MODEL_CONVERSATION or MODEL_RESEARCH in the worker environment, with provider keys injected from Secret Manager. Private Google calls remain pinned to Vertex. |
| `SEARCH_SUGGESTIONS_REQUIRED`, `PUBLIC_MERCHANTS` | Set the first to 1 when a protected Google display is required. Limit external merchant lookup to approved public names. |
| `TRACING_ENABLED`, `TRACE_SAMPLE_RATE`, `TRACE_TIMEOUT_SECONDS` | Cloud traces default on, sample rate 1 and timeout two seconds. |

**Specialist switches.** In Firestore, open collection `users`, document `personal`, subcollection `system`. Create documents `gmail_agent`, `calendar_agent` and `finance_agent` with string field `mode` set to `reads` for owner testing, then `full` for proposals after verifying previews. For `research_agent` set `audience` to `owner` and `mode` to `single` for simple searches or `full` for local follow-ups. Missing settings use legacy handlers. Return to `legacy` to roll back. Switches do not replace authentication or revoke permissions. Use `/briefing` to configure opt-in morning delivery, `/briefing off` to stop it.

**Optional release federation.** Manual deployment is the default. The [Production workflow](../.github/workflows/deploy.yml) skips public repositories, including public forks. Publishing a GitHub release does not deploy the bot. Use a separate protected private deployment repository only. Set `release` in private tfvars to an object with `repository` (owner/repo), `repository_id` and `owner_id` (numeric strings from the repository API). Review and apply the plan. Set Actions variables GCP_PROJECT_ID, GCP_REGION, WIF_PROVIDER and RELEASE_ACCOUNT from your config and outputs release_provider and release_account. Set RELEASES_ENABLED=true only after a merged PR and green main CI. Set DEPLOY_REPO locally for lifecycle controls. Never give public forks cloud credentials.

## 9. Troubleshooting

| Symptom | First check |
|---|---|
| No Telegram reply | Confirm private chat, API webhook path, worker traffic, queue and scheduler. Inspect the delivery stage with [diagnostics](diagnostics.md). |
| Portal 403 | Check active Google account, IAP audience and owner email. Use the IAM proxy during bootstrap. |
| Expired Google access | Reconnect from the affected chat. If pairing is already in progress, finish it first. If revocation is pending, wait for cleanup before retrying /connect. Check /connections for other services. |
| OAuth mismatch | Compare the callback output exactly with the Workspace client, including scheme, path and trailing slash. Check test users and expired grants. |
| Terraform or image error | Verify project, region, API enablement, ADC and the pushed image. Stop on existing resources or unexpected deletes. |
| Model/search unavailable | Check worker AI settings, Vertex access, provider quotas, household allowance and grounding. Never paste prompts or private mail in issues. |
| Hebrew appears broken | Install the fonts and Pango packages from Quick start, then regenerate a synthetic report. |
| Slow first message | Inspect worker startup and model timings. Minimum instances can reduce cold starts but incur ongoing cost. |
| Higher costs | Check Billing by service and region, Artifact Registry images, stored data and active minimum instances. Review [rollback and cleanup](runbooks/rollback.md). |
