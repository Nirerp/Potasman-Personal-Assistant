# Separate external Google Auth Platform project. No OAuth secret values in state.
variable "workspace_project" {
  type    = string
  default = ""
}
variable "workspace_rollout" {
  type    = string
  default = "off"
  validation {
    condition     = contains(["off", "owner", "family"], var.workspace_rollout)
    error_message = "Use off, owner or family."
  }
}
variable "oauth_image" {
  type    = string
  default = ""
}
locals {
  bootstrap = var.workspace_project != ""
  connected = local.bootstrap && var.oauth_image != ""
  oauth_url = "https://financial-oauth-${data.google_project.p.number}.${var.region}.run.app"
  google_env = local.connected ? {
    GOOGLE_ROLLOUT = var.workspace_rollout
    GOOGLE_URL     = local.oauth_url
    GOOGLE_KEY     = google_kms_crypto_key.workspace[0].id
  } : {}
  google_secrets = local.connected ? { GOOGLE_CLIENT_ID = "nexus-google-id", GOOGLE_CLIENT_SECRET = "nexus-google-secret" } : {}
}
resource "google_project" "workspace" {
  count           = local.bootstrap ? 1 : 0
  project_id      = var.workspace_project
  name            = "Potasman Workspace"
  deletion_policy = "PREVENT"
}
resource "google_project_service" "workspace" {
  for_each           = local.bootstrap ? toset(["gmail.googleapis.com", "gmailmcp.googleapis.com", "calendar-json.googleapis.com", "calendarmcp.googleapis.com"]) : toset([])
  project            = google_project.workspace[0].project_id
  service            = each.key
  disable_on_destroy = false
}
resource "google_secret_manager_secret" "workspace" {
  for_each  = local.bootstrap ? toset(["nexus-google-id", "nexus-google-secret"]) : toset([])
  secret_id = each.key
  replication {
    auto {}
  }
}
resource "google_project_service" "workspace_kms" {
  count              = local.bootstrap ? 1 : 0
  service            = "cloudkms.googleapis.com"
  disable_on_destroy = false
}
resource "google_kms_key_ring" "workspace" {
  count      = local.bootstrap ? 1 : 0
  name       = "nexus-workspace"
  location   = var.region
  depends_on = [google_project_service.workspace_kms]
}
resource "google_kms_crypto_key" "workspace" {
  count    = local.bootstrap ? 1 : 0
  name     = "grants"
  key_ring = google_kms_key_ring.workspace[0].id
  lifecycle { prevent_destroy = true }
}
resource "google_service_account" "oauth" {
  count      = local.bootstrap ? 1 : 0
  account_id = "financial-oauth"
}
resource "google_logging_project_exclusion" "oauth" {
  count  = local.bootstrap ? 1 : 0
  name   = "exclude-sensitive-oauth-requests"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"financial-oauth\" AND log_id(\"run.googleapis.com/requests\")"
}
resource "google_kms_crypto_key_iam_member" "workspace" {
  for_each      = local.connected ? toset(["api", "worker", "oauth"]) : toset([])
  crypto_key_id = google_kms_crypto_key.workspace[0].id
  role          = each.key == "api" ? "roles/cloudkms.cryptoKeyEncrypter" : "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${each.key == "oauth" ? google_service_account.oauth[0].email : google_service_account.service[each.key].email}"
}
resource "google_secret_manager_secret_iam_member" "workspace" {
  for_each  = local.connected ? { for pair in setproduct(["worker", "oauth"], values(local.google_secrets)) : join("-", pair) => pair } : {}
  secret_id = google_secret_manager_secret.workspace[each.value[1]].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${each.value[0] == "oauth" ? google_service_account.oauth[0].email : google_service_account.service["worker"].email}"
}
resource "google_project_iam_custom_role" "oauth_queue" {
  count       = local.connected ? 1 : 0
  role_id     = "nexusOAuthStatus"
  title       = "Potasman OAuth pause check"
  permissions = ["cloudtasks.queues.get"]
}
resource "google_project_iam_member" "oauth" {
  for_each = local.connected ? toset(["database", "queue"]) : toset([])
  project  = var.project
  role     = each.key == "database" ? "roles/datastore.user" : google_project_iam_custom_role.oauth_queue[0].name
  member   = "serviceAccount:${google_service_account.oauth[0].email}"
}
resource "google_cloud_run_v2_service" "oauth" {
  count    = local.connected ? 1 : 0
  name     = "financial-oauth"
  location = var.region
  lifecycle {
    ignore_changes = [template[0].containers[0].image, traffic, client, client_version]
    precondition {
      condition     = var.multi_user_enabled && var.iap && var.telegram_chat != "" && can(regex("@sha256:[a-f0-9]{64}$", var.oauth_image))
      error_message = "Owner authentication, Telegram, multi-user support and a verified image digest are required."
    }
  }
  template {
    service_account = google_service_account.oauth[0].email
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }
    containers {
      image = var.oauth_image
      dynamic "env" {
        for_each = merge(local.google_env, { ROLE = "oauth", GCP_REGION = var.region, MULTI_USER_ENABLED = "1", CHAT_ID = var.telegram_chat, PROJECT_ID = var.project, BUCKET = google_storage_bucket.files.name })
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.google_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.workspace, google_logging_project_exclusion.oauth, google_project_iam_member.oauth, google_kms_crypto_key_iam_member.workspace]
}
resource "google_cloud_run_v2_service_iam_member" "oauth" {
  for_each = local.connected ? (var.release == null ? toset(["browser"]) : toset(["browser", "deploy"])) : toset([])
  name     = google_cloud_run_v2_service.oauth[0].name
  location = var.region
  role     = each.key == "browser" ? "roles/run.invoker" : google_project_iam_custom_role.rollout[0].name
  member   = each.key == "browser" ? "allUsers" : local.release_member
}
resource "google_service_account_iam_member" "oauth_deploy" {
  count              = local.connected && var.release != null ? 1 : 0
  service_account_id = google_service_account.oauth[0].name
  role               = "roles/iam.serviceAccountUser"
  member             = local.release_member
}
