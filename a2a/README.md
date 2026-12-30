# A2A で公開したエージェントに、本人が読めるデータだけを読ませる

1 つ上のディレクトリのエージェント（`app/`）を A2A で公開し、Cloud Run で動かすサンプルです。質問した本人のアクセストークンを受け取って検証し、そのメールアドレスを ADK のユーザー ID にします。

次の 3 つから呼び出せます。

- Gemini Enterprise（GE）
- 別の ADK エージェント（親エージェント。Agent Runtime で動かす）
- 自前の Web アプリ（ローカルで動かす）

![GE、親エージェント、自前の Web アプリから Cloud Run の A2A エージェントを呼び出し、auth manager から受け取った本人のトークンで BigQuery を読む構成図](../docs/a2a-overview.png)

検証用のサンプルで、本番での利用は想定していません。Cloud Run の Agent Identity と、ADK から auth manager を使う機能は Preview です。

| 場所 | 内容 |
|---|---|
| `server/main.py` | A2A サーバー。本人を確認できない呼び出しに 401 を返す |
| `server/caller.py` | アクセストークンを検証し、メールアドレスを取り出す |
| `parent_agent/` | 本人のトークンを付けて A2A エージェントを呼び出す親エージェント |
| `webapp/`、`ui/` | Google でログインして質問する Web アプリ（API と画面） |

## 前提条件

- 1 つ上の [README](../README.md) の手順 1〜4 を、BigQuery で終えていること。同じシェルで続ける（`PROJECT`、`LOC`、ADC の設定を使う）
- Docker、Node.js 22.18 以上、npm
- GE から呼び出す場合は、GE のアプリと利用者のライセンス

以降は、特に断りがなければリポジトリの直下で実行します。

```bash
export N=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
export SERVICE=ge-3lo-a2a
export APP_URL="https://$SERVICE-$N.$LOC.run.app"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com discoveryengine.googleapis.com
```

## 1. 呼び出し用の OAuth クライアントを作る

BigQuery の同意に使うものとは別に、「ウェブ アプリケーション」のクライアントを 1 つ作ります。質問した本人のトークンを取得するために使います。リダイレクト URI には次の 3 つを登録します。

- `https://vertexaisearch.cloud.google.com/oauth-redirect`
- `https://vertexaisearch.cloud.google.com/static/oauth/oauth.html`
- `http://localhost:8600/callback`

クライアント ID とシークレットを設定します。

```bash
export WEB_CLIENT_ID=
printf 'シークレット: '; read -rs WEB_CLIENT_SECRET; echo; export WEB_CLIENT_SECRET
```

## 2. Cloud Run にデプロイする

イメージを作って push します。

```bash
gcloud artifacts repositories create a2a --repository-format=docker --location="$LOC"
gcloud auth configure-docker "$LOC-docker.pkg.dev"
export IMG="$LOC-docker.pkg.dev/$PROJECT/a2a/$SERVICE:1"
docker build --platform linux/amd64 -f a2a/Dockerfile -t "$IMG" .
docker push "$IMG"
```

デプロイします。`ALLOWED_AUDIENCES` に書いたクライアント向けのトークンだけを受け付けます。`CONTINUE_URI` は、BigQuery に同意したあとに戻る URL です。ここでは Web アプリの URL にします。

```bash
gcloud beta run deploy "$SERVICE" --image="$IMG" --region="$LOC" --no-allow-unauthenticated \
  --functional-type=agent --identity-type=agent-identity \
  --min-instances=0 --max-instances=1 --memory=1Gi --timeout=120 \
  --set-env-vars="$(paste -sd, - <<EOF
LAB_PROJECT=$PROJECT
LAB_LOCATION=$LOC
TARGETS=bigquery
MODEL=gemini-3.8-flash
GOOGLE_GENAI_USE_VERTEXAI=true
GOOGLE_CLOUD_PROJECT=$PROJECT
GOOGLE_CLOUD_LOCATION=global
APP_URL=$APP_URL
ALLOWED_AUDIENCES=$WEB_CLIENT_ID
CONTINUE_URI=http://localhost:8600/commit
EOF
)"
```

会話はメモリに置いています。インスタンスを 2 つ以上にすると、同意のあとに質問を再開できないことがあります。

エージェントの ID に、モデルの呼び出しと、トークンの取得を許可します。

```bash
ORG=$(gcloud projects get-ancestors "$PROJECT" --format='csv[no-heading](type,id)' | awk -F, '$1=="organization"{print $2}')
DOMAIN=$([ -n "$ORG" ] && echo "org-$ORG" || echo "project-$N")     # 組織のないプロジェクトでは project-<番号>
AGENT="principal://agents.global.$DOMAIN.system.id.goog/resources/run/projects/$N/locations/$LOC/services/$SERVICE"
gcloud projects add-iam-policy-binding "$PROJECT" --member="$AGENT" --role=roles/aiplatform.user --condition=None
gcloud agent-identity auth-providers add-iam-policy-binding bigquery-3lo --project="$PROJECT" --location="$LOC" \
  --member="$AGENT" --role=roles/agentidentity.user
```

> [!WARNING]
> `roles/agentidentity.user` の付与先は `infra/` の Terraform も管理しています。あとで `terraform apply` を実行すると、ここで足した付与は外れます。その場合は、最後のコマンドをもう一度実行します。

## 3. Web アプリから呼び出す

コマンドを実行しているアカウントに、Cloud Run の呼び出しを許可します。

```bash
gcloud run services add-iam-policy-binding "$SERVICE" --region="$LOC" \
  --member="user:$(gcloud config get-value account)" --role=roles/run.invoker
```

画面をビルドし、起動します。

```bash
npm --prefix a2a/ui ci && npm --prefix a2a/ui run build
export A2A_BASE_URL="$APP_URL/a2a"
export AUTH_PROVIDER="projects/$PROJECT/locations/$LOC/authProviders/bigquery-3lo"
a2a/run_webapp.sh
```

`http://localhost:8600` を開き、A と B でそれぞれログインして質問します。A では 1 行、B では 403 が返ります。シークレットとトークンは API のプロセスだけが持ち、ブラウザには渡しません。

確認できたら、Ctrl+C で止めてから次に進みます。

## 4. GE から直接呼び出す

`CONTINUE_URI` を GE の URL に変えます。Web アプリの同意に戻すときは、手順 2 の値にします。

```bash
gcloud run services update "$SERVICE" --region="$LOC" \
  --update-env-vars=CONTINUE_URI=https://vertexaisearch.cloud.google.com/validateUserId
```

GE のサービスエージェントに、Cloud Run の呼び出しを許可します。

```bash
gcloud run services add-iam-policy-binding "$SERVICE" --region="$LOC" \
  --member="serviceAccount:service-$N@gcp-sa-discoveryengine.iam.gserviceaccount.com" --role=roles/run.invoker
```

認可（authorization）を作る関数を定義し、A2A エージェント用に 1 つ作ります。認可はエージェントごとに必要です。

```bash
API="https://discoveryengine.googleapis.com/v1alpha/projects/$N/locations/global"
ge() { curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "X-Goog-User-Project: $PROJECT" -H "Content-Type: application/json" "$@"; }

create_authorization() {
  jq -n --arg id "$1" '{displayName: $id, serverSideOauth2: {
      clientId: env.WEB_CLIENT_ID, clientSecret: env.WEB_CLIENT_SECRET,
      tokenUri: "https://oauth2.googleapis.com/token",
      authorizationUri: "https://accounts.google.com/o/oauth2/v2/auth?access_type=offline&prompt=consent&response_type=code",
      scopes: ["openid", "email"],
      pkceVerificationEnabled: true}}' \
    | ge -X POST "$API/authorizations?authorizationId=$1" -d @- | jq -r '.name // .error.message'
}

create_authorization ge-3lo-a2a-auth
```

GE のアプリの ID を設定し、エージェントを登録します。エージェントカードは A2A 0.3 の形式、通信方式は `JSONRPC` にします。

```bash
APP_ID=
AGENTS="$API/collections/default_collection/engines/$APP_ID/assistants/default_assistant/agents"
CARD=$(jq -c --arg u "$APP_URL/a2a" '.url = $u | .preferredTransport = "JSONRPC"' a2a/parent_agent/card.json)
jq -n --arg card "$CARD" --arg auth "projects/$N/locations/global/authorizations/ge-3lo-a2a-auth" '{
    displayName: "ge-3lo-a2a",
    description: "使う人本人の同意と権限で BigQuery を読み、誰として動いているかと中身を答えるエージェント",
    a2aAgentDefinition: {jsonAgentCard: $card},
    authorizationConfig: {agentAuthorization: $auth}}' \
  | ge -X POST "$AGENTS" -d @- | jq -r '.name // .error.message'
```

1 つ上の README の手順 6 と同じ方法で、A と B に共有します。

GE でこのエージェントを開き、「BigQuery で誰として動いている？ `lab_a_only` の `sample` も読んで」と質問します。最初の質問では、本人確認用（`ge-3lo-a2a-auth`）の「承認」が表示されます。BigQuery にまだ同意していなければ、続けて BigQuery 用の「承認」も表示されます。許可すると、A では 1 行、B では 403 が返ります。

## 5. 親エージェントから呼び出す

親エージェント用の認可を作り、設定ファイルに書きます。

```bash
create_authorization ge-3lo-parent-auth
sed -e "s|^A2A_URL=.*|A2A_URL=$APP_URL/a2a|" -e "s|^GE_AUTH_ID=.*|GE_AUTH_ID=ge-3lo-parent-auth|" \
  a2a/parent_agent/.env.example > a2a/parent_agent/.env
```

デプロイします。

```bash
(cd a2a && uv run adk deploy agent_engine --project="$PROJECT" --region="$LOC" --display_name=ge-3lo-parent parent_agent)
```

出力の `reasoningEngines/` の後ろにある数字を設定し、親エージェントの ID に、モデルと Cloud Run の呼び出しを許可します。

```bash
PARENT_ENGINE_ID=
PARENT="principal://$(curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://$LOC-aiplatform.googleapis.com/v1beta1/projects/$PROJECT/locations/$LOC/reasoningEngines/$PARENT_ENGINE_ID" \
  | jq -r '.spec.effectiveIdentity | split("://") | last')"
gcloud projects add-iam-policy-binding "$PROJECT" --member="$PARENT" --role=roles/aiplatform.user --condition=None
gcloud run services add-iam-policy-binding "$SERVICE" --region="$LOC" --member="$PARENT" --role=roles/run.invoker
```

GE に登録し、A と B に共有します。手順 4 と同じ質問で、同じ結果になります。

```bash
jq -n --arg e "projects/$PROJECT/locations/$LOC/reasoningEngines/$PARENT_ENGINE_ID" \
  --arg auth "projects/$N/locations/global/authorizations/ge-3lo-parent-auth" '{
    displayName: "ge-3lo-parent",
    description: "BigQuery についての質問を A2A エージェントに渡すエージェント",
    adkAgentDefinition: {provisionedReasoningEngine: {reasoningEngine: $e}},
    authorizationConfig: {toolAuthorizations: [$auth]}}' \
  | ge -X POST "$AGENTS" -d @- | jq -r '.name // .error.message'
```

## トラブルシューティング

| 症状 | 確認・対処 |
|---|---|
| 401 `caller could not be verified` | 本人のトークンが届いているか、`ALLOWED_AUDIENCES` がトークンを発行したクライアントの ID と一致しているか確認する |
| Cloud Run の 403 | 呼び出すアカウントやエージェントに `roles/run.invoker` が付与されているか確認する |
| `Agent execution failed` | Cloud Run のログを確認する。`credentials:retrieve` の 500 なら、質問を送り直す |

## 注意点

- トークンの検証に使う tokeninfo は、公式ドキュメントでは診断用として紹介されています。本番では別の検証方法を検討してください
- GE が `X-Serverless-Authorization` を付けるのは、エージェントの URL が標準の `.run.app` のときです
- GE では、エージェントに設定した認可を別のエージェントに付け替えられないことがあります。新しいエージェントには新しい認可を作ります

## クリーンアップ

GE に登録した 2 つのエージェントを削除してから、認可を削除します。エージェントが残っていると、認可は削除できません。

```bash
for a in ge-3lo-a2a-auth ge-3lo-parent-auth; do ge -X DELETE "$API/authorizations/$a"; done
```

エージェントに付与したロールを外し、Cloud Run のサービス、イメージ、親エージェントを削除します。

```bash
for m in "$AGENT" "$PARENT"; do
  gcloud projects remove-iam-policy-binding "$PROJECT" --member="$m" --role=roles/aiplatform.user --condition=None
done
gcloud agent-identity auth-providers remove-iam-policy-binding bigquery-3lo --project="$PROJECT" --location="$LOC" \
  --member="$AGENT" --role=roles/agentidentity.user

gcloud run services delete "$SERVICE" --region="$LOC"
gcloud artifacts repositories delete a2a --location="$LOC"
curl -s -X DELETE -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://$LOC-aiplatform.googleapis.com/v1beta1/projects/$PROJECT/locations/$LOC/reasoningEngines/$PARENT_ENGINE_ID?force=true"
unset WEB_CLIENT_SECRET
```

手順 1 で作った OAuth クライアントは手動で削除します。続けて、1 つ上の README の「クリーンアップ」を行います。

## テスト

```bash
(cd a2a && uv run pytest)
```
