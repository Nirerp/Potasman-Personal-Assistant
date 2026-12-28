variable "image_tag" {
  type = string
}
variable "telegram_chat" {
  sensitive = true
  default   = ""
}
variable "multi_user_enabled" {
  type    = bool
  default = false
}
variable "iap" {
  default = false
}
variable "email" { type = string }
locals {
  services = toset(["worker", "api", "portal"])
  common = {
    GCP_REGION         = var.region
    MULTI_USER_ENABLED = var.multi_user_enabled ? "1" : "0"
    PROJECT_ID         = var.project
    BUCKET             = google_storage_bucket.files.name
    TASK_SA            = google_service_account.service["tasks"].email
  }
  grants = {
    for pair in setproduct(["api", "portal"], ["roles/datastore.user", "roles/cloudtasks.enqueuer"]) : join("-", pair) => pair
  }
}
resource "google_service_account" "service" {
  for_each   = toset(["worker", "api", "portal", "tasks"])
  account_id = "financial-${each.key}"
}
resource "google_project_iam_member" "permissions" {
  for_each = merge(local.grants, {
    wd = ["worker", "roles/datastore.user"]
    wa = ["worker", "roles/aiplatform.user"]
    wt = ["worker", "roles/cloudtasks.enqueuer"]
  })
  project = var.project
  role    = each.value[1]
  member  = "serviceAccount:${google_service_account.service[each.value[0]].email}"
}
resource "google_storage_bucket_iam_member" "files" {
  for_each = toset(["portal", "worker"])
  bucket   = google_storage_bucket.files.name
  role     = "roles/storage.objectUser"
  member   = "serviceAccount:${google_service_account.service[each.key].email}"
}
resource "google_service_account_iam_member" "act" {
  for_each           = local.services
  service_account_id = google_service_account.service["tasks"].name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.service[each.key].email}"
}
resource "google_secret_manager_secret_iam_member" "access" {
  for_each  = merge({ "device-auth" = "api" }, nonsensitive(var.telegram_chat == "") ? {} : { "telegram-token" = "worker", "telegram-secret" = "api" })
  secret_id = each.key
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.service[each.value].email}"
}
resource "google_cloud_run_v2_service" "app" {
  # The release workflow owns client metadata, revisions and traffic after bootstrap.
  lifecycle {
    ignore_changes = [template[0].containers[0].image, traffic, client, client_version]
  }
  for_each            = local.services
  name                = "financial-${each.key}"
  location            = var.region
  deletion_protection = false
  iap_enabled         = each.key == "portal" && var.iap
  template {
    service_account                  = google_service_account.service[each.key].email
    max_instance_request_concurrency = each.key == "worker" ? 1 : 8
    scaling {
      min_instance_count = 0
      max_instance_count = each.key == "worker" ? 1 : 2
    }
    containers {
      image = "${var.region}-docker.pkg.dev/${var.project}/financial/agent:${var.image_tag}"
      resources {
        limits   = { cpu = "1", memory = each.key == "worker" ? "2Gi" : "512Mi" }
        cpu_idle = true
      }
      dynamic "env" {
        for_each = merge(local.common, each.key == "portal" ? {} : local.google_env, each.key == "portal" && var.iap ? { IAP_AUDIENCE = "/projects/${data.google_project.p.number}/locations/${var.region}/services/financial-portal" } : {}, {
          ROLE         = each.key
          PORTAL_EMAIL = var.email
          IAM_ONLY     = each.key == "portal" && !var.iap ? "1" : "0"
          CHAT_ID      = var.telegram_chat
          AI_ENABLED   = each.key == "worker" ? "1" : "0"
          WORKER_URL   = "https://financial-worker-${data.google_project.p.number}.${var.region}.run.app"
          PORTAL_URL   = "https://financial-portal-${data.google_project.p.number}.${var.region}.run.app"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = each.key == "api" ? merge({ DEVICE_AUTH = "device-auth" }, nonsensitive(var.telegram_chat == "") ? {} : { TELEGRAM_SECRET = "telegram-secret" }) : each.key == "worker" && nonsensitive(var.telegram_chat != "") ? merge({ TELEGRAM_TOKEN = "telegram-token" }, local.google_secrets) : {}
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
  depends_on = [google_secret_manager_secret_iam_member.access, google_secret_manager_secret_iam_member.workspace, google_kms_crypto_key_iam_member.workspace]
}
resource "google_cloud_run_v2_service_iam_member" "invoke" {
  for_each = local.services
  location = var.region
  name     = google_cloud_run_v2_service.app[each.key].name
  role     = "roles/run.invoker"
  member   = each.key == "api" ? "allUsers" : each.key == "worker" ? "serviceAccount:${google_service_account.service["tasks"].email}" : "user:${var.email}"
}

# Keep the owner's bootstrap binding stable across cutover and rollback.
resource "google_cloud_run_v2_service_iam_member" "iap" {
  count    = var.iap ? 1 : 0
  location = var.region
  name     = google_cloud_run_v2_service.app["portal"].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${data.google_project.p.number}@gcp-sa-iap.iam.gserviceaccount.com"
}
resource "google_cloud_scheduler_job" "tick" {
  name      = "agent-tick"
  schedule  = "*/15 * * * *"
  time_zone = "Asia/Jerusalem"
  http_target {
    uri         = "${google_cloud_run_v2_service.app["worker"].uri}/tick"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.service["tasks"].email
      audience              = google_cloud_run_v2_service.app["worker"].uri
    }
  }
}
output "urls" { value = { for k, v in google_cloud_run_v2_service.app : k => v.uri } }
