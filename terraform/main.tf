terraform {
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.0" }
  }
}
variable "project" { type = string }
variable "billing" { type = string }
provider "google" {
  user_project_override = true
  billing_project       = var.project
  project               = var.project
  region                = var.region
}
data "google_project" "p" {}
resource "google_billing_budget" "budget" {
  billing_account = var.billing
  display_name    = "Financial agent monthly"
  budget_filter {
    projects               = ["projects/${data.google_project.p.number}"]
    credit_types_treatment = "INCLUDE_ALL_CREDITS"
  }
  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(var.budget_units)
    }
  }
  dynamic "threshold_rules" {
    for_each = [0.5, 0.8, 1]
    content { threshold_percent = threshold_rules.value }
  }
}
resource "google_firestore_database" "db" {
  name            = "(default)"
  location_id     = var.region
  type            = "FIRESTORE_NATIVE"
  deletion_policy = "ABANDON"
}
resource "google_storage_bucket" "files" {
  name                        = "${var.project}-private"
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  soft_delete_policy { retention_duration_seconds = 0 }
  lifecycle_rule {
    condition {
      age            = 90
      matches_prefix = ["personal/conversations/", "members/conversations/"]
    }
    action { type = "Delete" }
  }
  lifecycle_rule {
    condition {
      age            = 7
      matches_prefix = ["personal/raw/", "members/raw/"]
    }
    action { type = "Delete" }
  }
}
resource "google_artifact_registry_repository" "repo" {
  location      = var.region
  repository_id = "financial"
  format        = "DOCKER"
  cleanup_policies {
    id     = "stale-untagged"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "2592000s"
    }
  }
  cleanup_policies {
    id     = "recent-builds"
    action = "KEEP"
    most_recent_versions { keep_count = 12 }
  }
}
resource "google_cloud_tasks_queue" "queue" {
  name     = "financial"
  location = var.region
  rate_limits {
    max_concurrent_dispatches = 1
    max_dispatches_per_second = 5
  }
  retry_config {
    max_attempts = 5
    min_backoff  = "5s"
    max_backoff  = "300s"
  }
}
