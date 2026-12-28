# The portal uses fixed server-side filters and returns allowlisted metadata only.
resource "google_project_iam_custom_role" "dashboard" {
  role_id = "financialDashboardReader"
  title   = "Financial dashboard telemetry reader"
  permissions = [
    "logging.logEntries.list", "cloudtrace.traces.get", "monitoring.timeSeries.list",
    "cloudtasks.queues.get", "cloudscheduler.jobs.get", "run.services.get"
  ]
}

resource "google_project_iam_member" "dashboard" {
  project = var.project
  role    = google_project_iam_custom_role.dashboard.name
  member  = "serviceAccount:${google_service_account.service["portal"].email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "owner" {
  count                  = var.iap ? 1 : 0
  project                = var.project
  cloud_run_service_name = google_cloud_run_v2_service.app["portal"].name
  location               = var.region
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "user:${var.email}"
}
