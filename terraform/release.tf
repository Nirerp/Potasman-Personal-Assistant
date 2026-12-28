# Production federation is restricted to this private repository's protected release workflow.
resource "google_project_service" "sts" {
  count              = var.release == null ? 0 : 1
  service            = "sts.googleapis.com"
  disable_on_destroy = false
}

resource "google_iam_workload_identity_pool" "github" {
  count                     = var.release == null ? 0 : 1
  workload_identity_pool_id = "financial-github"
  display_name              = "Financial Agent releases"
  depends_on                = [google_project_service.sts]
}

resource "google_iam_workload_identity_pool_provider" "release" {
  count                              = var.release == null ? 0 : 1
  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-release"
  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
  }
  attribute_condition = join(" && ", [
    "assertion.repository_id == '${var.release.repository_id}'",
    "assertion.repository_owner_id == '${var.release.owner_id}'",
    "assertion.repository_visibility == 'private'",
    "assertion.ref == 'refs/heads/main'",
    "assertion.ref_protected == 'true'",
    "assertion.workflow_ref == '${var.release.repository}/.github/workflows/deploy.yml@refs/heads/main'",
    "assertion.event_name in ['workflow_run','workflow_dispatch']"
  ])
  oidc { issuer_uri = "https://token.actions.githubusercontent.com" }
}

resource "google_service_account" "release" {
  count      = var.release == null ? 0 : 1
  account_id = "financial-release"
}

resource "google_service_account_iam_member" "release" {
  count              = var.release == null ? 0 : 1
  service_account_id = google_service_account.release[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repository_id/${var.release.repository_id}"
}

locals {
  release_member = var.release == null ? null : "serviceAccount:${google_service_account.release[0].email}"
}
resource "google_artifact_registry_repository_iam_member" "push" {
  count      = var.release == null ? 0 : 1
  location   = google_artifact_registry_repository.repo.location
  repository = google_artifact_registry_repository.repo.repository_id
  role       = "roles/artifactregistry.writer"
  member     = local.release_member
}

resource "google_project_iam_custom_role" "rollout" {
  count       = var.release == null ? 0 : 1
  role_id     = "financialServiceRollout"
  title       = "Read and roll out an existing financial service"
  permissions = ["run.services.get", "run.services.update", "run.revisions.get"]
}
resource "google_cloud_run_v2_service_iam_member" "probe" {
  count    = var.release == null ? 0 : 1
  location = var.region
  name     = google_cloud_run_v2_service.app["worker"].name
  role     = "roles/run.invoker"
  member   = local.release_member
}
resource "google_cloud_run_v2_service_iam_member" "deploy" {
  for_each = var.release == null ? toset([]) : local.services
  location = var.region
  name     = google_cloud_run_v2_service.app[each.key].name
  role     = google_project_iam_custom_role.rollout[0].name
  member   = local.release_member
}
resource "google_service_account_iam_member" "deploy" {
  for_each           = var.release == null ? toset([]) : local.services
  service_account_id = google_service_account.service[each.key].name
  role               = "roles/iam.serviceAccountUser"
  member             = local.release_member
}
resource "google_project_iam_custom_role" "monitor" {
  count       = var.release == null ? 0 : 1
  role_id     = "financialReleaseMonitor"
  title       = "Observe Cloud Run deployment operations"
  permissions = ["run.operations.get"]
}
resource "google_project_iam_member" "monitor" {
  count   = var.release == null ? 0 : 1
  project = var.project
  role    = google_project_iam_custom_role.monitor[0].name
  member  = local.release_member
}
output "release_provider" { value = var.release == null ? null : google_iam_workload_identity_pool_provider.release[0].name }
output "release_account" { value = var.release == null ? null : google_service_account.release[0].email }
