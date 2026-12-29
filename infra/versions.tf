terraform {
  # シークレットを state に残さない ephemeral 変数と write-only 引数に 1.11 以上が必要
  required_version = ">= 1.11"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
}

provider "google" {
  project               = var.project
  region                = var.location
  billing_project       = var.project
  user_project_override = true
}
