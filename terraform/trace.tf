# Structured stdout uses Cloud Run's existing logging integration.
resource "google_project_iam_member" "trace_writer" {
  for_each = local.services
  project  = var.project
  role     = "roles/cloudtrace.agent"
  member   = "serviceAccount:${google_service_account.service[each.key].email}"
}
