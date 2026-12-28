variable "region" {
  type    = string
  default = "europe-west1"
}
variable "budget_currency" {
  type        = string
  description = "Billing account currency code"
}
variable "budget_units" {
  type = number
  validation {
    condition     = var.budget_units > 0 && floor(var.budget_units) == var.budget_units
    error_message = "Set a positive whole monthly alert amount."
  }
}
variable "release" {
  description = "Optional private deployment repository. Leave null for manual deployment."
  type        = object({ repository = string, repository_id = string, owner_id = string })
  default     = null
  validation {
    condition     = var.release == null ? true : (can(regex("^[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+$", var.release.repository)) && can(regex("^[0-9]+$", var.release.repository_id)) && can(regex("^[0-9]+$", var.release.owner_id)))
    error_message = "Provide owner/repo and numeric GitHub IDs."
  }
}
