variable "operations_email" {
  type      = string
  sensitive = true
  default   = ""
}

locals {
  financial_services = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=~\"^financial-(api|worker|portal)$\""
  financial_logs     = "${local.financial_services} AND log_id(\"run.googleapis.com/stdout\") AND jsonPayload.schema=\"financial.v1\""
  operational_filters = {
    failures = "jsonPayload.outcome=\"failed\" AND NOT jsonPayload.stage=~\"^(request|telegram[.].*)$\""
    delivery = "jsonPayload.outcome=\"failed\" AND jsonPayload.stage=~\"^telegram[.]\""
  }
  immediate_filters = {
    exhausted = "jsonPayload.error_code=\"TASK_RETRY_EXHAUSTED\""
    stalled   = "jsonPayload.event=\"scheduler.tick.stalled\""
    budget80  = "jsonPayload.event=\"model.budget.ok\" AND jsonPayload.budget_percent=80"
    budget100 = "jsonPayload.event=\"model.budget.ok\" AND jsonPayload.budget_percent=100"
  }
  run_filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=monitoring.regex.full_match(\"financial-(api|worker|portal)\")"
  requests   = "${local.run_filter} AND metric.type=\"run.googleapis.com/request_count\""
  charts = {
    "Request volume by response class" = [local.requests, "ALIGN_DELTA", "metric.label.response_code_class"]
    "Request latency p95"              = ["${local.run_filter} AND metric.type=\"run.googleapis.com/request_latencies\"", "ALIGN_PERCENTILE_95", "resource.label.service_name"]
    "Queue depth"                      = ["resource.type=\"cloud_tasks_queue\" AND resource.labels.queue_id=\"financial\" AND metric.type=\"cloudtasks.googleapis.com/queue/depth\"", "ALIGN_MAX", "resource.label.queue_id"]
    "Failed operations by stage"       = ["resource.type=\"cloud_run_revision\" AND metric.type=\"logging.googleapis.com/user/financial/failures\"", "ALIGN_DELTA", "metric.label.stage"]
  }
  panels = {
    "Routing and skills"                = "jsonPayload.stage=(\"intent.resolve\" OR \"skill.invoke\")"
    "Fallbacks"                         = "jsonPayload.outcome=\"fallback\""
    "AI usage and budget thresholds"    = "jsonPayload.stage=~\"^model[.]\""
    "Classification and reconciliation" = "jsonPayload.stage=~\"^(finance|statement|spreadsheet)[.]\""
    "Retries and delays"                = "jsonPayload.stage=(\"worker.process\" OR \"scheduler.tick\")"
    "Telegram delivery"                 = "jsonPayload.stage=~\"^telegram[.]\""
  }
}

resource "google_monitoring_notification_channel" "operations" {
  display_name = "Financial operations"
  type         = "email"
  labels       = { email_address = var.operations_email }
  lifecycle {
    precondition {
      condition     = can(regex("^[^@ ]+@[^@ ]+$", var.operations_email))
      error_message = "Supply operations_email in private Terraform inputs."
    }
  }
}

resource "google_logging_metric" "operations" {
  for_each = local.operational_filters
  name     = "financial/${each.key}"
  filter   = "${local.financial_logs} AND ${each.value}"
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key        = "stage"
      value_type = "STRING"
    }
  }
  label_extractors = { stage = "EXTRACT(jsonPayload.stage)" }
}

resource "google_monitoring_alert_policy" "repeated" {
  for_each              = toset(["failures", "delivery", "http"])
  display_name          = "Financial agent repeated ${each.key}"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.operations.name]
  conditions {
    display_name = "Three occurrences within the window"
    condition_threshold {
      filter          = each.key == "http" ? "${local.requests} AND metric.labels.response_code_class=\"5xx\"" : "resource.type=\"cloud_run_revision\" AND metric.type=\"logging.googleapis.com/user/${google_logging_metric.operations[each.key].name}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 2
      duration        = "0s"
      aggregations {
        alignment_period     = each.key == "http" ? "600s" : "900s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields      = each.key == "failures" ? ["metric.label.stage"] : []
      }
    }
  }
  alert_strategy { auto_close = "1800s" }
}

resource "google_monitoring_alert_policy" "immediate" {
  for_each              = local.immediate_filters
  display_name          = "Financial agent ${each.key}"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.operations.name]
  conditions {
    display_name = "Operational threshold reached"
    condition_matched_log { filter = "${local.financial_logs} AND ${each.value}" }
  }
  alert_strategy {
    notification_rate_limit { period = "1800s" }
    auto_close = "1800s"
  }
}

resource "google_monitoring_dashboard" "operations" {
  depends_on = [google_logging_metric.operations]
  dashboard_json = jsonencode({
    displayName = "Financial agent operations"
    gridLayout = {
      columns = "2"
      widgets = concat([for name, spec in local.charts : {
        title = name
        xyChart = { dataSets = [{
          plotType = "LINE"
          timeSeriesQuery = { timeSeriesFilter = {
            filter = spec[0]
            aggregation = {
              alignmentPeriod    = "300s"
              perSeriesAligner   = spec[1]
              crossSeriesReducer = spec[1] == "ALIGN_PERCENTILE_95" ? "REDUCE_MAX" : "REDUCE_SUM"
              groupByFields      = [spec[2]]
            }
          } }
        }] }
        }], [for name, filter in local.panels : {
        title     = name
        logsPanel = { filter = "${local.financial_logs} AND ${filter}" }
      }])
    }
  })
}
