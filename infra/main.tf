locals {
  auth_providers = {
    bigquery = {
      # access_type=offline と prompt=consent が無いとリフレッシュトークンが発行されない
      authorization_url = "https://accounts.google.com/o/oauth2/v2/auth?access_type=offline&prompt=consent"
      token_url         = "https://oauth2.googleapis.com/token"
      scopes            = ["https://www.googleapis.com/auth/bigquery.readonly"]
      pkce              = true
    }
    github = {
      authorization_url = "https://github.com/login/oauth/authorize"
      token_url         = "https://github.com/login/oauth/access_token"
      scopes            = ["read:user"]
      pkce              = true
    }
    jira = {
      # audience は Atlassian 側で必須
      authorization_url = "https://auth.atlassian.com/authorize?audience=api.atlassian.com&prompt=consent"
      token_url         = "https://auth.atlassian.com/oauth/token"
      scopes            = ["read:jira-work", "read:jira-user", "offline_access"]
      pkce              = null
    }
  }

  users = { a = var.user_a, b = var.user_b }
}

resource "google_project_service" "this" {
  for_each = toset([
    "agentidentity.googleapis.com",
    "agentregistry.googleapis.com",
    "aiplatform.googleapis.com",
    "apphub.googleapis.com",
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "discoveryengine.googleapis.com",
  ])

  service            = each.value
  disable_on_destroy = false
}

# --- auth provider ---

resource "google_agent_identity_auth_provider" "this" {
  for_each = local.auth_providers

  location         = var.location
  auth_provider_id = "${each.key}-3lo"
  allowed_scopes   = each.value.scopes

  auth_provider_type_params {
    three_legged_oauth {
      authorization_url        = each.value.authorization_url
      token_url                = each.value.token_url
      enable_pkce              = each.value.pkce
      client_id                = lookup(var.client_ids, each.key, null)
      client_secret_wo         = contains(keys(var.client_ids), each.key) ? var.client_secrets[each.key] : null
      client_secret_wo_version = contains(keys(var.client_ids), each.key) ? var.client_secret_version : null
    }
  }

  depends_on = [google_project_service.this]
}

# トークンを取得できる人をここだけで決める。Terraform の外で足された付与は、次の apply で外れる
resource "google_agent_identity_auth_provider_iam_binding" "token_user" {
  for_each = var.agent_principal == "" ? {} : google_agent_identity_auth_provider.this

  location         = each.value.location
  auth_provider_id = each.value.auth_provider_id
  role             = "roles/agentidentity.user"
  members = concat(
    [var.agent_principal],
    var.local_tester == "" ? [] : ["user:${var.local_tester}"],
  )
}

resource "google_project_iam_member" "agent_service_usage" {
  count = var.agent_principal == "" ? 0 : 1

  project = var.project
  role    = "roles/serviceusage.serviceUsageConsumer"
  member  = var.agent_principal
}

# --- 質問する人のロール ---

resource "google_project_iam_member" "bigquery_job_user" {
  for_each = local.users

  project = var.project
  role    = "roles/bigquery.jobUser"
  member  = "user:${each.value}"

  depends_on = [google_project_service.this]
}

resource "google_project_iam_member" "gemini_enterprise_user" {
  for_each = local.users

  project = var.project
  role    = "roles/discoveryengine.user"
  member  = "user:${each.value}"

  depends_on = [google_project_service.this]
}

# --- A だけが読めるテーブル ---

resource "google_bigquery_dataset" "a_only" {
  dataset_id                 = "lab_a_only"
  location                   = "US"
  delete_contents_on_destroy = true

  depends_on = [google_project_service.this]
}

resource "google_bigquery_job" "sample" {
  # 同じジョブ ID は使い回せないので、データセットの作成時刻を含める
  job_id   = "create_sample_${google_bigquery_dataset.a_only.creation_time}"
  location = google_bigquery_dataset.a_only.location

  query {
    query              = "CREATE TABLE `${var.project}.${google_bigquery_dataset.a_only.dataset_id}.sample` AS SELECT 1 AS id, 'A だけに見える行' AS note"
    use_legacy_sql     = false
    create_disposition = ""
    write_disposition  = ""
  }
}

resource "google_bigquery_dataset_iam_member" "a_viewer" {
  dataset_id = google_bigquery_dataset.a_only.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "user:${var.user_a}"
}
