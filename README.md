# Gemini Enterprise から本人の権限で BigQuery・GitHub・Jira を読むエージェント

Gemini Enterprise（GE）で質問した人の同意と権限で、BigQuery・GitHub・Jira の API を呼び出す ADK エージェントです。3-legged OAuth（3LO）の同意とトークンの保管には、Agent Identity の auth manager を使います。auth manager には、接続先ごとに auth provider を作ります。auth provider は、OAuth の設定（クライアント ID、シークレット、URL、スコープ）を登録するリソースです。

![GE で質問すると、エージェントが auth manager から本人のトークンを受け取り、BigQuery・GitHub・Jira の API を本人の権限で呼ぶ構成図](docs/overview.drawio.png)

検証用のサンプルで、本番での利用は想定していません。auth manager は GA ですが、ADK から使うための機能は、ADK のドキュメントで Preview とされています。

| 場所 | 内容 |
|---|---|
| `infra/` | auth provider、IAM ロール、A だけが読める動作確認用のテーブルを作る Terraform |
| `app/agent.py` | エージェントの定義。ツールごとに auth provider とスコープを指定する |
| `app/targets/` | BigQuery、GitHub、Jira を呼び出すツール |
| `scripts/check_token_access.py` | 指定したユーザー ID のトークンを取得できるかを調べる |
| [`a2a/`](a2a/README.md) | このエージェントを A2A で公開し、GE、別のエージェント、Web アプリから呼び出すサンプル |
| `docs/notes.md` | 設定の補足、トークンを取得できるロール、未検証の項目 |

## 前提条件

- 課金が有効な検証用プロジェクト。Agent Runtime などの従量課金が発生します
- コマンドを実行するアカウントに、プロジェクトのオーナーと `roles/agentidentity.admin`
- gcloud（動作を確認した版は 584.0.0）、Terraform 1.11 以上、uv、Python 3.13、git、curl、jq
- GE のアプリと、利用者のライセンス（手順 6 で使用。無料トライアルでも可）。アプリの場所は global を前提にしています

コマンドは bash の書き方です。zsh では、貼り付けたコマンドの `#` 以降がコメントとして扱われるように、先に `setopt interactivecomments` を実行します。特に断りがなければ、リポジトリの直下で実行します。

```bash
git clone https://github.com/y-mae-dev/gemini-enterprise-3lo-agent.git && cd gemini-enterprise-3lo-agent
```

検証用プロジェクトの ID を設定します。

```bash
export PROJECT=
```

ログインし、Terraform が使う API を有効にします。

```bash
export LOC=us-central1     # エージェントと auth provider は同じリージョンに置く。global は不可
gcloud config set project "$PROJECT"

# Terraform と adk deploy は、gcloud auth login ではなく Application Default Credentials（ADC）の認証情報を使う
# ~/.config/gcloud にある既存の ADC を上書きしないよう、保存先を変える。gcloud と同じアカウントでログインする
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default login
export GOOGLE_APPLICATION_CREDENTIALS=~/.config/gcloud-lab/application_default_credentials.json
export GOOGLE_CLOUD_QUOTA_PROJECT="$PROJECT"

# Terraform が API の有効化と IAM の変更に使う
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com
```

## 手順の流れ

`terraform apply` は、手順 1 と手順 4 の 2 回実行します。OAuth アプリに登録するリダイレクト URI は 1 回目の `apply` のあとに、ロールの付与先になるエージェントの ID はデプロイのあとに決まるためです。

動作は、BigQuery のテーブルを読めるアカウント A と、読めないアカウント B で比べます。

## 1. auth provider とテーブルを作成する

`infra/terraform.tfvars` に、プロジェクト ID と、A と B のメールアドレスを書きます。B には、プロジェクトのオーナー・編集者・閲覧者や BigQuery の閲覧ロールを付与しません。付与すると B もテーブルを読めるようになり、A との違いを確認できません。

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
| BigQuery | Google Cloud の「API とサービス」→「認証情報」→ OAuth クライアント ID | 先に同意画面を設定する。対象は「内部」。「外部」なら、利用者をテストユーザーに登録する。クライアントの種類は「ウェブ アプリケーション」 |
| GitHub | Settings → Developer settings → OAuth Apps | ホームページは `http://localhost:8501`、「Expire user access tokens」はオン |
| Jira | Atlassian Developer console → Create → OAuth 2.0 integration | 「Resource-level」を選び、Jira API に `read:jira-work` と `read:jira-user` を追加。作成者以外も使うなら、Distribution で共有を有効にする |

発行されたクライアント ID は、`infra/terraform.tfvars` の `client_ids` に、行頭の `#` を外して書きます。使わない接続先の行は `#` を付けたままにします。シークレットは手順 4 で入力します。

## 3. デプロイする

設定ファイルを作ります。

```bash
cp app/.env.example app/.env
```

`app/.env` の `LAB_PROJECT` にプロジェクト ID を書きます。`TARGETS` は、最初は `bigquery` のままにします。Jira を使うときは、`JIRA_PROJECT` を自分のプロジェクトのキーに変えます。

```bash
uv sync
uv run adk deploy agent_engine --project="$PROJECT" --region="$LOC" --display_name=ge-3lo-lab app
```

出力の `reasoningEngines/` の後ろにある数字を設定します。

```bash
export ENGINE_ID=
```

接続先を増やすときは `TARGETS` を変え、`adk deploy` のコマンドに `--agent_engine_id="$ENGINE_ID"` を足して再デプロイします。

エージェントの ID を表示し、`infra/terraform.tfvars` の `agent_principal` に、行頭の `#` を外して書きます。手順 5 を試すなら、`local_tester` に自分のメールアドレスも書きます。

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

`client_ids` を書いたあとは、`plan` と `apply` のたびに `TF_VAR_client_secrets` が必要です。Terraform はシークレットの値を保存しないため、値を変えただけでは差し替わりません。差し替えるときは、`terraform.tfvars` に `client_secret_version = 2` のように、前より大きい数を書きます。

> [!WARNING]
> `roles/agentidentity.user` があると、その auth provider に同意した全員のトークンを取得できます。`local_tester` は、ローカルで試す間だけ設定してください。
>
> Agent Runtime の API を直接呼び出せる人は、ほかのユーザーの ID を指定できます。GE の利用者には、Agent Runtime を呼び出す権限を付与しないでください。

このロールの付与先は Terraform が管理します。コンソールなどで足した付与は `plan` に差分として表示され、`apply` で外れます。ロールの反映には数分かかることがあります。直後に 403 になったら、少し待ってから試します。

## 5. GE なしで試す（任意）

ADK のリポジトリにあるサンプルのクライアントアプリをローカルで動かし、エージェントを呼び出します。別の端末を使うときは、前提条件の環境変数と `ENGINE_ID` を先に設定します。

```bash
# リポジトリの外で動かす。( ) で囲んであるので、終了すると元のディレクトリに戻る
# このクライアントは自分の認証情報で動くので、試した版に固定する
(
mkdir -p ~/ge-3lo-client && cd ~/ge-3lo-client || exit 1
git clone --depth 1 --branch v2.17.1 --filter=blob:none --sparse https://github.com/google/adk-python.git
git -C adk-python sparse-checkout set contributing/samples/integrations/gcp_auth/client
# adk-python の中だと uv の版の指定で止まることがあるので、クライアントの部分だけ外にコピーする
cp -R adk-python/contributing/samples/integrations/gcp_auth/client gcp-auth-client && cd gcp-auth-client
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -r requirements.txt "google-adk[agent-identity,mcp]==2.17.1"
GOOGLE_CLOUD_PROJECT="$PROJECT" GOOGLE_CLOUD_LOCATION="$LOC" AGENT_ID="$ENGINE_ID" \
  .venv/bin/uvicorn main:app --host 127.0.0.1 --port 8501
)
```

`http://localhost:8501` を開き、Project ID と Location を入力して「Load Remote Agents」を押します。「Select Engine」でエージェントを選び、「Save & Apply Settings」を押してから質問します。同意画面が開かないときは、「Open login window manually.」から開き、許可したあとに質問を送り直します。`127.0.0.1` ではリダイレクト先が一致しません。終了するときは Ctrl+C を押します。

> [!WARNING]
> このクライアントは、入力したユーザー ID を検証せずに使います。ほかのユーザーの ID を入力すると、そのユーザーのトークンで動きます。ローカルでの検証だけに使い、公開しないでください。

A と B で比べるときは、Chrome のプロファイルを分け、質問の前にユーザー ID を別の値に変えます。初期値はどちらも `default_user_id` で、同じ ID のままだと、先に同意したアカウントのトークンが使われます。

検証が終わったら、`terraform.tfvars` の `local_tester` を消して、もう一度 `apply` します。

## 6. GE に登録する

`app/.env` の `CONTINUE_URI` は、同意のあとに戻る URL です。GE で使うために `https://vertexaisearch.cloud.google.com/validateUserId` に変え、再デプロイします。手順 5 をもう一度試すときは、`http://localhost:8501/commit` に戻して再デプロイします。

次に、GE のアプリの ID を調べます。

```bash
N=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
BASE="https://discoveryengine.googleapis.com/v1alpha/projects/$N/locations/global/collections/default_collection"
ge() { curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "X-Goog-User-Project: $PROJECT" -H "Content-Type: application/json" "$@"; }

ge "$BASE/engines" | jq -r '.engines[].name | split("/") | last'
```

表示された ID と、共有する A と B のメールアドレスを設定します。

```bash
APP_ID=
USER_A=
USER_B=
```

エージェントを登録し、A と B に共有します。

```bash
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

コンソールから登録する場合は、[公式の手順](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent)に従います。同意とトークンの保管は auth manager が行うので、「Authorizations」は空のまま進みます。

登録できたら、GE で次のように質問します。

| 接続先 | 質問 | 返る内容 |
|---|---|---|
| BigQuery | `lab_a_only` の `sample` を読んで | A は 1 行、B は 403 |
| GitHub | GitHub では誰として動いている？リポジトリも一覧して | 同意したアカウントのログイン名と公開リポジトリ |
| Jira | Jira では誰として動いている？課題も一覧して | 同意したアカウントの表示名と課題 |

## トラブルシューティング

| 症状 | 確認・対処 |
|---|---|
| `authProviders.retrieveCredentials` の 403 | エージェントに、手順 4 の `agentidentity.user` が付与されているか確認する。手順 5 では、自分のアカウントにも必要 |
| BigQuery の 403 | 質問した人に、テーブルを読む権限があるか確認する。B の 403 は想定どおり |
| redirect_uri のエラー | OAuth アプリのリダイレクト URI が、手順 1 の URI と一致しているか確認する |
| 同意を繰り返し求められる | `infra/main.tf` で、Google は認可 URL に `access_type=offline`、Jira はスコープに `offline_access` があるか確認する |
| 回答が空、または返らない | Agent Runtime のログを確認する。モデルの 404 なら `app/.env` の `MODEL` を変えて再デプロイし、`credentials:retrieve` の 500 なら数分後に質問を送り直す |
| Atlassian で「Access denied」 | Jira のサイトが停止していないか確認し、停止中なら再有効化する |

## クリーンアップ

先に同意を取り消し、そのあとで `terraform destroy` を実行します。`destroy` では、`lab_a_only` の中のテーブルも削除されます。有効にした API はそのまま残ります。

同意したときのユーザー ID を設定します。GE ではメールアドレス、手順 5 のクライアントでは入力した値です。

```bash
export USER_ID=
```

3 つの接続先の同意を取り消します。ユーザー ID が複数あるときは、ID を変えて繰り返します。

```bash
for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers revoke-authorization $p --user-id="$USER_ID" --project="$PROJECT" --location="$LOC"
done
```

Terraform で作ったものを削除します。

```bash
terraform -chdir=infra destroy     # TF_VAR_client_secrets も必要。削除では使わないので、仮の値でもよい
unset TF_VAR_client_secrets
```

削除した auth provider の名前は、30 日ほど再利用できません。その間は、同じプロジェクトで手順 1 からやり直せません。

ADC も取り消します。

```bash
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default revoke
unset GOOGLE_APPLICATION_CREDENTIALS GOOGLE_CLOUD_QUOTA_PROJECT
```

次のものは手動で削除します。

- GE に登録したエージェントと、GE のアプリ
- Agent Runtime にデプロイしたエージェント
- Google、GitHub、Atlassian に登録した OAuth アプリ
- `~/ge-3lo-client`

プロジェクトを削除しても、GitHub と Atlassian の OAuth アプリ、ローカルの ADC は残ります。

## テスト

```bash
uv run pytest
```

## ライセンス

[MIT](LICENSE)
