output "redirect_urls" {
  description = "OAuth アプリに登録するリダイレクト URI"
  value = {
    for k, p in google_agent_identity_auth_provider.this :
    k => p.auth_provider_type_params[0].three_legged_oauth[0].redirect_url
  }
}
