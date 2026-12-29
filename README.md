# Gemini Enterprise から本人の権限で BigQuery・GitHub・Jira を読むエージェント

Gemini Enterprise（GE）で質問した人の同意と権限で、BigQuery・GitHub・Jira の API を呼び出す ADK エージェントです。3-legged OAuth の同意とトークンの保管には、Agent Identity の auth manager を使います。

![GE で質問すると、エージェントが auth manager から本人のトークンを受け取り、BigQuery・GitHub・Jira の API を本人の権限で呼ぶ構成図](docs/overview.drawio.png)

検証用のサンプルで、本番での利用は想定していません。auth manager は GA ですが、ADK から使うための機能は、ADK のドキュメントで Preview とされています。

| 場所 | 内容 |
|---|---|
| `infra/` | auth provider、IAM ロール、比較用のテーブルを作る Terraform |
| `app/agent.py` | エージェントの定義。ツールごとに auth provider とスコープを指定する |
| `app/targets/` | BigQuery、GitHub、Jira を呼び出すツール |
| `scripts/check_token_access.py` | 指定したユーザー ID のトークンを取得できるかを調べる |
| `docs/notes.md` | 設定の補足、トークンを取得できるロール、未検証の項目 |

## 前提条件

- 課金が有効な検証用プロジェクトと、そのオーナー権限。Agent Runtime などの従量課金が発生します
- auth provider を作る人に `roles/agentidentity.admin`
- gcloud（動作を確認した版は 584.0.0）、Terraform 1.11 以上、uv、Python 3.13、git、curl、jq
- GE のアプリと、使う人のライセンス（手順 6 で使用。無料トライアルでも可）。アプリの場所は global を前提にしています

コマンドは bash の書き方です。zsh では、先に `setopt interactivecomments` を実行します。

```bash
export PROJECT=検証用プロジェクトのID
export LOC=us-central1     # エージェントと auth provider は同じリージョンに置く。global は不可
gcloud config set project "$PROJECT"

# Terraform と adk deploy は gcloud auth login ではなく ADC を使う。普段の ADC を上書きしないよう別の場所に作る
# gcloud と同じアカウントでログインする
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default login
export GOOGLE_APPLICATION_CREDENTIALS=~/.config/gcloud-lab/application_default_credentials.json
export GOOGLE_CLOUD_QUOTA_PROJECT="$PROJECT"

# Terraform が API の有効化と IAM の変更に使う
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com
```

## 1. auth provider とテーブルを作成する

`infra/terraform.tfvars` に、プロジェクト ID と、A・B のメールアドレスを書きます。A だけが読めるテーブルを作るので、B には、プロジェクトのオーナー・編集者・閲覧者や BigQuery の閲覧ロールを付与しません。

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars
terraform -chdir=infra init
terraform -chdir=infra apply                  # 内容を確認して yes
terraform -chdir=infra output redirect_urls   # 手順 2 で使うリダイレクト URI
```

## 2. OAuth アプリを登録する

リダイレクト URI には、手順 1 で表示された URI を登録します。

| 接続先 | 登録する場所 | 設定 |
|---|---|---|
| BigQuery | Google Cloud の「API とサービス」→「認証情報」→ OAuth クライアント ID | 先に同意画面を設定する。対象は「内部」。「外部」なら、使う人をテストユーザーに登録する。クライアントの種類は「ウェブ アプリケーション」 |
| GitHub | Settings → Developer settings → OAuth Apps | ホームページは `http://localhost:8501`、「Expire user access tokens」はオン |
| Jira | Atlassian Developer console → Create → OAuth 2.0 integration | 「Resource-level」を選び、Jira API に `read:jira-work` と `read:jira-user` を追加。作成者以外も使うなら、Distribution で共有を有効にする |

発行されたクライアント ID は、`infra/terraform.tfvars` の `client_ids` に書きます。使わない接続先は書かなくてかまいません。シークレットは手順 4 で入力します。

## 3. デプロイする

```bash
cp app/.env.example app/.env      # LAB_PROJECT などを埋める。最初は TARGETS=bigquery のまま。Jira は JIRA_PROJECT を自分のキーに変える
uv sync
uv run adk deploy agent_engine --project="$PROJECT" --region="$LOC" --display_name=ge-3lo-lab app

export ENGINE_ID=出力の reasoningEngines/ の後ろの数字
```

接続先を増やすときは `TARGETS` を変え、同じコマンドに `--agent_engine_id="$ENGINE_ID"` を足して再デプロイします。

エージェントの ID を表示し、`infra/terraform.tfvars` の `agent_principal` に書きます。手順 5 を試すなら、`local_tester` に自分のメールアドレスも書きます。

```bash
curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://$LOC-aiplatform.googleapis.com/v1beta1/projects/$PROJECT/locations/$LOC/reasoningEngines/$ENGINE_ID" \
  | jq -r '"principal://" + (.spec.effectiveIdentity | split("://") | last)'
```

## 4. シークレットとロールを設定する

シークレットは環境変数で渡します。Terraform の state には残りません。

```bash
printf 'BigQuery の secret: '; read -rs S_BQ; echo
printf 'GitHub の secret: ';   read -rs S_GH; echo     # 使わない接続先は Enter
printf 'Jira の secret: ';     read -rs S_JIRA; echo
export TF_VAR_client_secrets=$(S_BQ="$S_BQ" S_GH="$S_GH" S_JIRA="$S_JIRA" \
  jq -n '{bigquery: env.S_BQ, github: env.S_GH, jira: env.S_JIRA}')
unset S_BQ S_GH S_JIRA

terraform -chdir=infra apply
```

`client_ids` を書いたあとは、`plan` と `apply` のたびに `TF_VAR_client_secrets` が必要です。シークレットを差し替えるときは、`terraform.tfvars` に `client_secret_version = 2` のように、前より大きい数を書きます。

> [!WARNING]
> `roles/agentidentity.user` があると、その auth provider に同意した全員のトークンを取得できます。`local_tester` は、ローカルで試す間だけ設定してください。
>
> Agent Runtime の API を直接呼び出せる人は、ほかのユーザーの ID を指定できます。GE の利用者には、Agent Runtime を呼び出す権限を付与しないでください。

このロールの付与先は Terraform が管理します。コンソールなどで足した付与は `plan` に差分として表示され、`apply` で外れます。ロールの反映には数分かかることがあります。直後に 403 になったら、少し待ってから試します。

## 5. GE なしで試す

```bash
# リポジトリの外で動かす。別の端末を使うときは、前提条件の環境変数と ENGINE_ID を先に設定する
# このクライアントは自分の認証情報で動くので、試した版に固定する
mkdir -p ~/ge-3lo-client && cd ~/ge-3lo-client
git clone --depth 1 --branch v2.17.1 --filter=blob:none --sparse https://github.com/google/adk-python.git
git -C adk-python sparse-checkout set contributing/samples/integrations/gcp_auth/client
# adk-python の中だと uv の版の指定で止まることがあるので、クライアントの部分だけ外にコピーする
cp -R adk-python/contributing/samples/integrations/gcp_auth/client gcp-auth-client && cd gcp-auth-client
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -r requirements.txt "google-adk[agent-identity,mcp]==2.17.1"
GOOGLE_CLOUD_PROJECT="$PROJECT" GOOGLE_CLOUD_LOCATION="$LOC" AGENT_ID="$ENGINE_ID" \
  .venv/bin/uvicorn main:app --host 127.0.0.1 --port 8501
```

`http://localhost:8501` を開いて質問します。`127.0.0.1` ではリダイレクト先が一致しません。

> [!WARNING]
> このクライアントは、入力したユーザー ID を検証せずに使います。他人の ID を入力すると、その人のトークンで動きます。ローカルでの検証だけに使い、公開しないでください。

2 人で比べるときは、Chrome のプロファイルを分け、質問の前にユーザー ID を別の値に変えます。初期値は全員 `default_user_id` です。

検証が終わったら、`terraform.tfvars` の `local_tester` を消して、もう一度 `apply` します。

## 6. GE に登録する

1. `app/.env` の `CONTINUE_URI` を `https://vertexaisearch.cloud.google.com/validateUserId` に変え、再デプロイする（手順 5 に戻るときは `http://localhost:8501/commit` に戻して再デプロイする）
2. 次のコマンドで、エージェントの登録と共有をする

```bash
export USER_A=Aさんのメールアドレス USER_B=Bさんのメールアドレス
N=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
BASE="https://discoveryengine.googleapis.com/v1alpha/projects/$N/locations/global/collections/default_collection"
ge() { curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "X-Goog-User-Project: $PROJECT" -H "Content-Type: application/json" "$@"; }

ge "$BASE/engines" | jq -r '.engines[].name | split("/") | last'     # アプリの ID を出す
APP_ID=上で出たID
AGENTS="$BASE/engines/$APP_ID/assistants/default_assistant/agents"

# 登録する。description は、GE がこのエージェントを呼ぶか判断する材料になる
RES=$(jq -n --arg e "projects/$PROJECT/locations/$LOC/reasoningEngines/$ENGINE_ID" '{
    displayName: "ge-3lo-lab",
    description: "使う人本人の同意と権限でデータを読み、誰として動いているかと中身を答えるエージェント",
    adkAgentDefinition: {provisionedReasoningEngine: {reasoningEngine: $e}}}' \
  | ge -X POST "$AGENTS" -d @-)
AGENT_ID=$(jq -r '.name // empty | split("/") | last' <<<"$RES")

if [ -z "$AGENT_ID" ]; then
  echo "登録に失敗しました: $RES"
else
  # 共有する。登録した直後の、共有先が空の状態で使う（今ある共有先は上書きされる）
  ge "$AGENTS/${AGENT_ID}:getIamPolicy" \
    | jq --arg a "user:$USER_A" --arg b "user:$USER_B" \
      '{policy: {etag, bindings: [{role: "roles/discoveryengine.agentUser", members: [$a, $b]}]}}' \
    | ge -X POST "$AGENTS/${AGENT_ID}:setIamPolicy" -d @-
fi
```

コンソールから登録する場合は、[公式の手順](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent)に従い、「Authorizations」は空のまま進みます。

登録できたら、GE で次のように質問します。

| 接続先 | 質問 | 返る内容 |
|---|---|---|
| BigQuery | `lab_a_only` の `sample` を読んで | A は 1 行、B は 403 |
| GitHub | GitHub では誰として動いている？リポジトリも一覧して | 同意したアカウントのログイン名と公開リポジトリ |
| Jira | Jira では誰として動いている？課題も一覧して | 同意したアカウントの表示名と課題 |

## トラブルシューティング

| 症状 | 確認・対処 |
|---|---|
| `authProviders.retrieveCredentials` の 403 | 手順 4 のロールの付与 |
| BigQuery の 403 | 質問した人の BigQuery の権限 |
| redirect_uri のエラー | OAuth アプリのリダイレクト URI が、手順 1 の URI と一致しているか |
| 同意を繰り返し求められる | 認可 URL の `access_type=offline`（Google）、スコープの `offline_access`（Jira） |
| 回答が空、または返らない | Runtime のログ。モデルの 404 なら `MODEL` を変更、`credentials:retrieve` の 500 なら数分後に再送 |
| Atlassian で「Access denied」 | Jira のサイトが停止していないか。停止中なら再有効化する |

## クリーンアップ

同意を取り消してから、Terraform で作ったものを削除します。`destroy` では、`lab_a_only` の中のテーブルも削除されます。有効にした API はそのまま残ります。

```bash
# USER_ID はエージェントを使ったときのユーザー ID。GE ではメールアドレス、手順 5 のクライアントでは入力値。使った ID の数だけ繰り返す
for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers revoke-authorization $p --user-id="$USER_ID" --project="$PROJECT" --location="$LOC"
done

terraform -chdir=infra destroy     # TF_VAR_client_secrets も必要
unset TF_VAR_client_secrets
```

削除した auth provider の名前は、30 日ほど再利用できません。その間は、同じプロジェクトで手順 1 からやり直せません。

ADC も取り消します。

```bash
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default revoke
unset GOOGLE_APPLICATION_CREDENTIALS GOOGLE_CLOUD_QUOTA_PROJECT
```

残りは、GE のアプリと登録したエージェント、Agent Runtime、各サービスの OAuth アプリ、`~/ge-3lo-client` です。プロジェクトを削除しても、GitHub と Atlassian の OAuth アプリ、ローカルの ADC は残ります。

## テスト

```bash
uv run pytest
```

## ライセンス

[MIT](LICENSE)
