# 補足

手順は [README](../README.md) にあります。同意の流れの図は [3lo-agent-architecture.drawio](3lo-agent-architecture.drawio) です（draw.io で開く）。

## auth provider

- `--allowed-scopes` は、要求できるスコープの上限です。空にすると、どのスコープでも要求できます。
- Google の認可 URL に `access_type=offline` と `prompt=consent` がないと、リフレッシュトークンが発行されません。
- Jira の認可 URL には `audience=api.atlassian.com` が必要です。
- 削除した auth provider の名前は、30 日ほど使えません。

## OAuth アプリ

- Google の対象は、組織のプロジェクトなら「内部」を選びます。「外部」でテスト中のままだと、テストユーザーの登録が必要で、同意は 7 日で切れます。
- GitHub の `read:user` で見えるのは、公開リポジトリだけです。非公開リポジトリも読むなら、`app/.env` の `GITHUB_SCOPE` を `repo` に変え、auth provider の上限にも追加します。`repo` には書き込みの権限も含まれます。
- Atlassian のアプリは、共有を有効にするまで、作った本人しか許可できません。
- Jira の課題の一覧は、更新の新しい順に 20 件までです。

## デプロイ

- `app/.agent_engine_config.json` の `identity_type` で、エージェント固有の ID を付けています。指定しないと共有のサービスアカウントで動き、ロールの付与先がありません。
- 同じファイルで、Python 3.13、最小 0 台、最大 1 台を指定しています。
- `app/requirements.txt` は `uv.lock` と同じ版に固定しています。
- Gemini 3.6 Flash は、新規のプロジェクトと非アクティブなプロジェクトでは利用できません（[公式](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-6-flash)）。

## ユーザー ID

auth manager は、渡されたユーザー ID に対応するトークンを返します。ID が本人のものかどうかは確認しません。

- GE から使うと、ログイン中のアカウントのメールアドレスがユーザー ID になります。
- サンプルクライアントと Agent Runtime の API では、呼び出し側が指定した値がユーザー ID になります。Agent Runtime を直接呼び出せる人は制限してください。
- サンプルクライアントで済ませた同意は ID が違うため、GE では改めて同意が必要です。

## トークンを取得できるロール

他のユーザーのトークンを取得できるかは、`roles/agentidentity.user` の有無で変わります。

| 取得する側のロール | 他のユーザーのトークン |
|---|---|
| オーナー + `agentidentity.admin` + `agentidentity.user` | 取得できる |
| オーナー + `agentidentity.admin` | 403 |
| `agentidentity.user`（ほかは `bigquery.jobUser` のみ） | 取得できる |
| `bigquery.jobUser` のみ | 403 |

オーナーと `agentidentity.admin` は、自分に `agentidentity.user` を付与できます。ロールの付与と削除は、反映まで 1 分前後かかります。

次のコマンドで確認できます。検証用アカウントのユーザー ID だけに使ってください。トークンの値は表示しません。

```bash
uv run python scripts/check_token_access.py \
  "projects/$PROJECT/locations/$LOC/authProviders/bigquery-3lo" "Bさんのユーザー ID" \
  https://www.googleapis.com/auth/bigquery.readonly
```

## 未検証の項目

- 上限の外のスコープを要求したときに拒否されるか
- GitHub のトークンの有効期限（8 時間）が切れたあとのリフレッシュ
- 定期実行のように、本人がいない場面での同意とトークンの更新
- `credentials:retrieve` が 500 を返すことがある原因

Atlassian の MCP サーバーは、自分で登録した 3LO アプリを受け付けていないため（[ROVO-870](https://jira.atlassian.com/browse/ROVO-870)）、Jira は REST API を直接呼び出しています。

## 参考資料

- [3LO と auth manager](https://docs.cloud.google.com/iam/docs/auth-with-3lo-v2)
- [auth-providers create のオプション](https://docs.cloud.google.com/sdk/gcloud/reference/agent-identity/auth-providers/create)
- [GitHub で試す公式の演習](https://codelabs.developers.google.com/agent-identity-auth-manager?hl=en)
- [GitHub の OAuth スコープ](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)
- [Atlassian の 3LO](https://developer.atlassian.com/cloud/confluence/oauth-2-3lo-apps/)
- [Google の OAuth の対象](https://support.google.com/cloud/answer/15549945)
