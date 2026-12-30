# 補足

手順は [README](../README.md) にあります。同意の流れの図は [3lo-agent-architecture.drawio](3lo-agent-architecture.drawio) です（draw.io で開く）。

## auth provider

- `allowed_scopes` は、要求できるスコープの上限です。空にすると、どのスコープでも要求できます。
- Google の認可 URL に `access_type=offline` と `prompt=consent` がないと、リフレッシュトークンが発行されません。
- Jira の認可 URL には `audience=api.atlassian.com` が必要です。
- `enable_pkce` で PKCE を有効にすると、認可コードを横取りされてもトークンに交換できません。BigQuery と GitHub で有効にしています。Atlassian の 3LO の文書には PKCE の記載が見当たらないため、Jira では有効にしていません。
- Google Cloud コンソールの Agent Registry からも作成できます。先にエージェントのデプロイが必要です（[公式の手順](https://docs.cloud.google.com/iam/docs/auth-with-3lo-v2)）。
- 削除した auth provider の名前は、30 日ほど使えません。名前、リージョン、プロジェクトを変えると作り直しになるので、`plan` に `must be replaced` が出ていないか確認します。
- auth provider の設定を変えると、シークレットも一緒に送り直されます。シークレットを渡し忘れると登録済みの値が消えるおそれがあるため、`client_ids` にある接続先のシークレットが無いときは、適用前にエラーで止めています。
- state にシークレットは残りませんが、メールアドレスとクライアント ID は残ります。`*.tfstate` と `*.tfvars` は git の対象から外しています。

## OAuth アプリ

- Google の同意画面の「対象」は、組織のプロジェクトなら「内部」を選びます。「外部」でテスト中のままだと、テストユーザーの登録が必要で、同意は 7 日で切れます。
- GitHub の `read:user` で見えるのは、公開リポジトリだけです。非公開リポジトリも読むなら、`app/.env` の `GITHUB_SCOPE` を `repo` に変え、`infra/main.tf` の `github` の `scopes` にも `repo` を追加して、`apply` と再デプロイをします。`repo` には書き込みの権限も含まれます。
- GitHub は、OAuth App より GitHub App を推奨しています。リポジトリごとに読み取りだけの権限を付けられるので、非公開リポジトリを読む場合に向いています（[公式の比較](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/differences-between-github-apps-and-oauth-apps)）。auth manager とも組み合わせて使えます。
  - コールバック URL に auth provider のリダイレクト URI を設定し、GitHub App の Client ID とシークレットを auth provider に登録します。認可 URL、トークン URL、`app/targets/github.py` は OAuth App と同じです。
  - 権限はスコープではなく、GitHub App の設定で決まります。リポジトリの一覧だけなら、Repository permissions の Metadata を Read-only にします。
  - GitHub App は、読ませるリポジトリを選んでインストールします。一覧に出るのは、選んだリポジトリと公開リポジトリです。選んでいない非公開リポジトリは出ません。
- Atlassian のアプリは、共有を有効にするまで、作った本人しか許可できません。
- Jira の課題の一覧は、更新の新しい順に 20 件までです。
- Atlassian の MCP サーバーは、自分で登録した 3LO アプリを受け付けていないため（[ROVO-870](https://jira.atlassian.com/browse/ROVO-870)）、Jira は REST API を直接呼び出しています。

## デプロイ

- `app/.agent_engine_config.json` の `identity_type` で、エージェント固有の ID を付けています。指定しないと共有のサービスアカウントで動き、ロールの付与先がありません。
- 同じファイルで、Python 3.13、最小 0 台、最大 1 台を指定しています。
- `app/requirements.txt` は `uv.lock` と同じ版に固定しています。
- Gemini 3.6 Flash は、新規のプロジェクトと非アクティブなプロジェクトでは利用できません（[公式](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-6-flash)）。

## ユーザー ID

auth manager は、渡されたユーザー ID に対応するトークンを返します。ID が本人のものかどうかは確認しません。

- GE から使うと、ログイン中のアカウントのメールアドレスがユーザー ID になります。
- ADK のサンプルクライアント（README の手順 5）と Agent Runtime の API では、呼び出し時に指定した値がユーザー ID になります。Agent Runtime を直接呼び出せる人は制限してください。
- サンプルクライアントで済ませた同意は ID が違うため、GE では改めて同意が必要です。

## トークンを取得できるロール

ほかのユーザーのトークンを取得できるかは、`roles/agentidentity.user` の有無で変わります。

| 付与されているロール | ほかのユーザーのトークン |
|---|---|
| オーナー + `agentidentity.admin` + `agentidentity.user` | 取得できる |
| オーナー + `agentidentity.admin` | 403 |
| `agentidentity.user`（ほかは `bigquery.jobUser` のみ） | 取得できる |
| `bigquery.jobUser` のみ | 403 |

公式のロール一覧では、`roles/iamconnectors.user` にも同じ権限が含まれています（試していません）。オーナーや `agentidentity.admin` のように、auth provider の IAM ポリシーを変更できるロールを持つ人は、自分に `agentidentity.user` を付与できます。ロールの付与と削除は、反映まで 1 分前後かかりました。[公式の目安](https://docs.cloud.google.com/iam/docs/access-change-propagation)は通常 2 分、場合によっては 7 分以上です。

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

## 参考資料

- [3LO と auth manager](https://docs.cloud.google.com/iam/docs/auth-with-3lo-v2)
- [auth-providers create のオプション](https://docs.cloud.google.com/sdk/gcloud/reference/agent-identity/auth-providers/create)
- [GitHub で試す公式の演習](https://codelabs.developers.google.com/agent-identity-auth-manager?hl=en)
- [GitHub の OAuth スコープ](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)
- [Atlassian の 3LO](https://developer.atlassian.com/cloud/confluence/oauth-2-3lo-apps/)
- [Google の OAuth の対象](https://support.google.com/cloud/answer/15549945)
