output "workspace_callback" {
  value = local.bootstrap ? "${local.oauth_url}/callback" : null
}
output "repository" {
  value = "${var.region}-docker.pkg.dev/${var.project}/financial/agent"
}
