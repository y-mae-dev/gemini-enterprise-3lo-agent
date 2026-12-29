variable "project" {
  description = "検証用プロジェクトの ID"
  type        = string
}

variable "location" {
  description = "auth provider のリージョン。Agent Runtime と同じにする"
  type        = string
  default     = "us-central1"
}

variable "user_a" {
  description = "テーブルを読めるユーザーのメールアドレス"
  type        = string
}

variable "user_b" {
  description = "テーブルを読めないユーザーのメールアドレス"
  type        = string
}

variable "client_ids" {
  description = "OAuth アプリのクライアント ID。キーは bigquery、github、jira"
  type        = map(string)
  default     = {}

  validation {
    condition     = length(setsubtract(keys(var.client_ids), ["bigquery", "github", "jira"])) == 0
    error_message = "キーに使えるのは bigquery、github、jira です。"
  }

  # シークレットなしで auth provider を更新すると、登録済みのシークレットが消えるため止める
  validation {
    condition     = alltrue([for k in keys(var.client_ids) : try(length(var.client_secrets[k]) > 0, false)])
    error_message = "client_ids に書いた接続先のシークレットを、すべて TF_VAR_client_secrets で渡してください。"
  }
}

variable "client_secrets" {
  description = "OAuth アプリのクライアントシークレット。ファイルに書かず、環境変数 TF_VAR_client_secrets で渡す"
  type        = map(string)
  default     = {}
  sensitive   = true
  ephemeral   = true
}

variable "client_secret_version" {
  description = "シークレットを差し替えるときに 1 増やす"
  type        = number
  default     = 1
}

variable "agent_principal" {
  description = "エージェントの ID（principal://...）。デプロイしたあとに設定する"
  type        = string
  default     = ""

  validation {
    condition     = var.agent_principal == "" || startswith(var.agent_principal, "principal://")
    error_message = "principal:// で始まる ID を指定してください。"
  }
}

variable "local_tester" {
  description = "ローカルのクライアントで試す人のメールアドレス。同意した全員のトークンを取得できるので、試す間だけ設定する"
  type        = string
  default     = ""
}
