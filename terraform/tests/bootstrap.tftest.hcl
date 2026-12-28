mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
}
variables {
  project          = "demo-sandbox"
  email            = "owner@example.org"
  operations_email = "alerts@example.org"
  billing          = "000000-000000-000000"
  image_tag        = "initial"
  budget_currency  = "USD"
  budget_units     = 10
  region           = "us-central1"
}
run "minimal" {
  command = plan
  assert {
    condition     = length(google_service_account.release) == 0 && length(google_cloud_run_v2_service.oauth) == 0 && length(google_cloud_run_v2_service.app) == 3
    error_message = "Expected three core services, no optional releases or OAuth."
  }
}
run "personal" {
  command = plan
  variables {
    telegram_chat      = "123"
    multi_user_enabled = true
    iap                = true
    workspace_project  = "demo-workspace"
    workspace_rollout  = "owner"
    oauth_image        = "us-central1-docker.pkg.dev/demo-sandbox/financial/agent@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  assert {
    condition     = length(google_cloud_run_v2_service.oauth) == 1 && length(google_cloud_run_v2_service_iam_member.oauth) == 1
    error_message = "Expected OAuth without deploy grants."
  }
}
run "opt_in_release" {
  command = plan
  variables {
    release = { repository = "example/private", repository_id = "123", owner_id = "456" }
  }
  assert {
    condition     = length(google_service_account.release) == 1
    error_message = "Expected release identity."
  }
}
