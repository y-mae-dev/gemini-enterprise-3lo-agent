# 本人の権限（3LO）で BigQuery・GitHub・Jira を読む

Gemini Enterprise（GE）に登録するエージェントを、**ユーザー本人の同意と権限**で動かして検証するための手順です。
同意とトークンの保管は Agent Identity の auth manager に任せます。構成と同意の流れの図は [docs/3lo-agent-architecture.drawio](docs/3lo-agent-architecture.drawio) にあります（draw.io で開く）。

検証用のサンプルです。本番でそのまま使うことは想定していません。ADK のドキュメントでは、auth manager の機能は Preview とされています（2026-12-29 時点）。

- 2026-12-26 時点の公式文書をもとに書き、**2026-12-29 に、手順 1〜6 を BigQuery で、GitHub と Jira は GE から 1 人で通しました。**
- 自動テストでは、auth manager・各 API・モデルをモックに差し替えて、次を確認しています（google-adk 2.17.1、`uv run pytest`）。
  1. 同意が無い間は接続先の API を呼ばず、使った接続先の分だけ同意を求める
  2. 同意した人のトークンだけが、その接続先に送られる
  3. 別の人が使うと、その人の同意をあらためて求める。20 人が同時に使っても、同意の URL は入れ替わらない
  4. 403 はそのまま伝わり、トークンは返事に出ない

## 検証内容

| 順番 | 接続先 | 聞くこと | 本人の権限なら |
|---|---|---|---|
| 1 | BigQuery | 「BigQuery では誰として動いている？エージェント自身とも比べて」 | 本人のメールアドレスが返る。エージェント自身は権限が無ければ 403、あれば別の ID が返る |
| 2 | GitHub | 「GitHub では誰として動いている？リポジトリも一覧して」 | 自分のログイン名が返る |
| 3 | Jira | 「Jira では誰として動いている？SCRUM の課題も一覧して」 | 自分の表示名と、自分に見える課題だけが返る |

いちばん差が出るのは、**見える範囲の違う 2 人目**で同じことを聞いたときです。1 人で試す場合は、本人から BigQuery の権限を一時的に削除して、同じ質問が 403 になるかを見ます。

## 前提条件

- 課金が有効な検証用プロジェクトと、そのオーナー。API の有効化、プロジェクトの IAM の変更、データセットの作成、デプロイまで行うためです。デプロイすると Agent Runtime などの従量課金が始まります
- gcloud（`bq` を含む）、uv、Python 3.13、git、curl、jq。gcloud は `gcloud agent-identity auth-providers create --help` が出れば使える（584.0.0 で、手順 1・2 のオプションがあることを確認）
- 自分に付与するロール: auth provider の作成と権限の付与に使う `roles/agentidentity.admin`。オーナーと `roles/agentidentity.editor` にも作成の権限は入っています。12/29 にオーナーだけで試すと 403 でしたが、API を有効にした約 8 秒後だったので、反映待ちだった可能性があります（未確認）
- コマンドは bash の書き方です。zsh では、行の途中からの `#` のコメントを使えるように、先に `setopt interactivecomments` を実行します

```bash
export PROJECT=検証用プロジェクトのID
export LOC=us-central1     # エージェントと auth provider は同じリージョンに置く。global は不可
gcloud config set project "$PROJECT"
gcloud services enable agentidentity.googleapis.com agentregistry.googleapis.com \
  aiplatform.googleapis.com apphub.googleapis.com bigquery.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com discoveryengine.googleapis.com
```

### 2 人で比べるデータを用意する

2 人で比べるのは BigQuery だけにします。A だけが読めるデータセットを作ります。B にもクエリを実行する権限は付与します。無いと「誰として動いている？」の時点で 403 になり、見える範囲を比べられません。

```bash
export USER_A=Aさんのメールアドレス
export USER_B=Bさんのメールアドレス

for u in "$USER_A" "$USER_B"; do
  gcloud projects add-iam-policy-binding "$PROJECT" --condition=None \
    --role=roles/bigquery.jobUser --member="user:$u"
done

bq --project_id="$PROJECT" --location=US mk --dataset lab_a_only
bq --project_id="$PROJECT" --location=US query --use_legacy_sql=false \
  "CREATE TABLE lab_a_only.sample AS SELECT 1 AS id, 'A だけに見える行' AS note"
bq --project_id="$PROJECT" --location=US query --use_legacy_sql=false \
  "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA lab_a_only TO 'user:$USER_A'"
```

B に、プロジェクト全体のオーナー・編集者・閲覧者や BigQuery の閲覧のロールが付いていないことも見ます。付いていると、B にも見えて差が出ません。

| 聞くこと | A | B |
|---|---|---|
| 誰として動いている？ | A のメールアドレス | B のメールアドレス |
| 見えるテーブルを一覧して | `lab_a_only` の `sample` | `lab_a_only` が出ない |
| `lab_a_only` の `sample` を読んで | 1 行返る | 403 |

12/29 は 1 行目と 3 行目を試し、表のとおりになりました。1 行目は BigQuery のジョブの記録でも、それぞれ本人の名義でした。3 行目はテーブルを直接読む API（`tabledata.list`）を使うので、ジョブの記録には出ません。

## 1. auth provider を作る

OAuth アプリの登録にリダイレクト URI が必要なので、先に auth provider を作成して URI を取得します。

```bash
# BigQuery。access_type=offline と prompt=consent が無いとリフレッシュトークンが発行されない
gcloud agent-identity auth-providers create bigquery-3lo --project="$PROJECT" --location="$LOC" \
  --three-legged-oauth-authorization-url="https://accounts.google.com/o/oauth2/v2/auth?access_type=offline&prompt=consent" \
  --three-legged-oauth-token-url="https://oauth2.googleapis.com/token" \
  --allowed-scopes="https://www.googleapis.com/auth/bigquery.readonly"

# GitHub
gcloud agent-identity auth-providers create github-3lo --project="$PROJECT" --location="$LOC" \
  --three-legged-oauth-authorization-url="https://github.com/login/oauth/authorize" \
  --three-legged-oauth-token-url="https://github.com/login/oauth/access_token" \
  --allowed-scopes="read:user"

# Jira。audience は Atlassian 側で必須
gcloud agent-identity auth-providers create jira-3lo --project="$PROJECT" --location="$LOC" \
  --three-legged-oauth-authorization-url="https://auth.atlassian.com/authorize?audience=api.atlassian.com&prompt=consent" \
  --three-legged-oauth-token-url="https://auth.atlassian.com/oauth/token" \
  --allowed-scopes="read:jira-work,read:jira-user,offline_access"

# リダイレクト URI を表示する
for p in bigquery-3lo github-3lo jira-3lo; do
  echo "$p: $(gcloud agent-identity auth-providers describe $p --project="$PROJECT" --location="$LOC" \
    --format='value(authProviderTypeParams.threeLeggedOauth.redirectUrl)')"
done
```

`--allowed-scopes` は、その auth provider で要求できるスコープの上限です。空だと、どのスコープでも要求できます。12/29 に、上の値を付けた状態で 3 つとも読めることを確かめました。上限の外のスコープが拒否されるかは試していません。

Jira の URL にパラメータを付ける書き方は、Google の説明には例がありません。12/29 にこの形で同意が最後まで通りました。Atlassian の Developer console が出す認可 URL の見本にも、同じ 2 つのパラメータが付いています。

## 2. OAuth アプリを登録する

どれもリダイレクト URI に、手順 1 で表示された URI をそのまま登録します。

| 接続先 | 登録する場所 | 設定 |
|---|---|---|
| BigQuery | Google Cloud の「API とサービス」→「認証情報」→ OAuth クライアント ID | 種類は「ウェブ アプリケーション」 |
| GitHub | Settings → Developer settings → OAuth Apps | ホームページは `http://localhost:8501`、Device Flow とワイルドカードはオフ、「Expire user access tokens」はオン（初期設定） |
| Jira | Atlassian Developer console → Create → OAuth 2.0 integration | アクセスの範囲は「Resource-level」（同意のときに選んだサイトだけ）。Jira API に `read:jira-work` と `read:jira-user` を追加 |

- **BigQuery:** 組織のプロジェクトなら対象を「内部」にすると楽です。「外部」でテスト中のままだと、テストユーザーに自分を足す必要があり、同意は 7 日で切れます
- **GitHub:** 最初は `read:user` だけで、見えるのは公開リポジトリまでです。非公開も見るなら `.env` の `GITHUB_SCOPE` を `repo` に変え、`auth-providers update github-3lo --add-allowed-scopes=repo` で上限も広げます。`repo` は書き込みも含む広い許可です。12/29 は GE から聞いて自分のログイン名が返り、一覧は公開リポジトリだけでした。BigQuery の同意が済んでいても GitHub の同意は別に求められ、1 回の同意でログイン名と一覧の両方が返りました
- **トークンの有効期限:** BigQuery は最後に使ってから約 4 時間半、Jira は約 4 時間あけて使っても、同意し直さずに読めました（Google のアクセストークンの有効期限は通常 1 時間）。GitHub は有効期限（8 時間）が切れたあとのリフレッシュを未検証です
- **Jira:** 作ったアプリは、共有を有効にするまで作った本人しか許可できません。12/29 は GE から聞いて Jira の自分の表示名が返り、課題も並びました。一覧は更新の新しい順に 20 件までです。22 件あるプロジェクトで試すと、古い 2 件は出ませんでした
- **Jira のサイト:** 無料のサイトは、非アクティブな状態が続くと停止されます。先にブラウザで開き、課題が見えることを確かめます

登録できたら、ID とシークレットを auth provider に入れます。gcloud は既定で、渡した引数を値ごと `~/.config/gcloud/logs/` に書きます。`--three-legged-oauth-client-secret` にそのまま渡すと、シークレットがログに平文で残ります。ログを止め、値はファイル経由で渡します。

```bash
P=bigquery-3lo      # github-3lo、jira-3lo でも繰り返す
printf 'Client ID: ';     read -r  CID
printf 'Client secret: '; read -rs CSEC; echo
CLOUDSDK_CORE_DISABLE_FILE_LOGGING=true \
gcloud agent-identity auth-providers update "$P" --project="$PROJECT" --location="$LOC" \
  --flags-file=<(printf -- '--three-legged-oauth-client-id: "%s"\n--three-legged-oauth-client-secret: "%s"\n' "$CID" "$CSEC")
unset CSEC
```

ダミーの値で、bash と zsh のどちらでもログに残らず、値が引数として読まれることを確かめています（gcloud 584.0.0）。`--verbosity=debug` を付けると画面に出るので付けません。

## 3. デプロイする

```bash
cp app/.env.example app/.env      # LAB_PROJECT などを埋める。最初は TARGETS=bigquery のまま。Jira は JIRA_PROJECT を自分のキーに変える
uv sync

# adk deploy は gcloud auth login ではなく ADC を使う。普段の ADC を上書きしないよう別の場所に作る
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default login
export GOOGLE_APPLICATION_CREDENTIALS=~/.config/gcloud-lab/application_default_credentials.json
export GOOGLE_CLOUD_QUOTA_PROJECT="$PROJECT"

uv run adk deploy agent_engine --project="$PROJECT" --region="$LOC" --display_name=ge-3lo-lab app

export ENGINE_ID=出力の reasoningEngines/ の後ろの数字
```

ここから先は端末を 2 つ使います。新しい端末では、このリポジトリに移ってから次を実行し直します。忘れると、普段の ADC で動きます。

```bash
export PROJECT=検証用プロジェクトのID LOC=us-central1 ENGINE_ID=上の数字
export GOOGLE_APPLICATION_CREDENTIALS=~/.config/gcloud-lab/application_default_credentials.json
export GOOGLE_CLOUD_QUOTA_PROJECT="$PROJECT"
```

`app/.agent_engine_config.json` の `identity_type` で、エージェント固有の ID を付けています。これが無いと共有のサービスアカウントで動き、手順 4 の付与先がありません。同じファイルで、待っている間は 0 台、最大 1 台にしています。Python の版（3.13）もここで指定し、依存は `app/requirements.txt` で `uv.lock` と同じ版に固定しています。12/29 に、この組み合わせでデプロイし、GE から 3 つの接続先を読めることを確かめました。指定しないと Python 3.11 で動きます。

モデルは `MODEL` で変えられます。12/29 に作ったプロジェクトでは `gemini-3.6-flash` が 404 になり、`gemini-3.8-flash` は使えました。3.6 は 2026-11-19 から、新規のプロジェクトと非アクティブなプロジェクトでは利用できず、2027-01-28 に停止する予定です（[公式](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-6-flash)）。返事が空のときは Runtime のログで 404 を探します。

接続先を増やすときは `TARGETS` を変え、同じコマンドに `--agent_engine_id="$ENGINE_ID"` を足して再デプロイします。ID が変わらないので、GE の登録もそのまま使えます。

## 4. エージェントに auth provider を使わせる

ID は手で組み立てず、実物から取ります。組織の無いプロジェクトでは形が変わるためです（`org-…` ではなく `proj-…`）。

```bash
ID=$(curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://$LOC-aiplatform.googleapis.com/v1beta1/projects/$PROJECT/locations/$LOC/reasoningEngines/$ENGINE_ID" \
  | uv run --no-project python -c 'import json,sys; print(json.load(sys.stdin)["spec"]["effectiveIdentity"].split("://")[-1])')

# auth manager の公式手順が、エージェントに要る権限として挙げているもの
gcloud projects add-iam-policy-binding "$PROJECT" --condition=None \
  --role=roles/serviceusage.serviceUsageConsumer --member="principal://$ID"

for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers add-iam-policy-binding $p --project="$PROJECT" --location="$LOC" \
    --role=roles/agentidentity.user --member="principal://$ID"
  # ローカルのクライアントで試す間だけ、自分にも付与する
  gcloud agent-identity auth-providers add-iam-policy-binding $p --project="$PROJECT" --location="$LOC" \
    --role=roles/agentidentity.user --member="user:$(gcloud config get-value account)"
done
```

## 5. GE なしで試す

GE のライセンスが無くても、Google のサンプルクライアントで同意から結果まで確認できます。

```bash
# 2 つ目の端末で。手順 3 の環境変数を設定してから、リポジトリの外で動かす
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

`http://localhost:8501` を開きます。`127.0.0.1` だとリダイレクト先が一致せず失敗します。同意した直後の返事は 1〜2 分かかることがあり、空のままなら同じ質問を送り直します。ポップアップが止められたら「Open login window manually.」から開きます。その場合は会話が自動で再開しないので、同意のあとに質問を送り直します。

このクライアントは、入力したユーザー ID をそのままエージェントに渡します。他人の ID を入力すれば、その人の同意済みトークンでエージェントが動きます。12/29 に、A がログインしている画面で ID だけを B のものに変えると、同意画面も出ずに B のメールアドレスが返りました。ローカルでの検証だけに使い、公開しないでください。

2 人で比べるときは、次の順で進めます。

1. A と B で Chrome のプロファイルを分ける（同意の情報が Cookie に入るため）
2. 質問する前に、画面のユーザー ID を A と B で別の値に変える。**初期値は全員 `default_user_id`** で、同じままだと、B の質問に A のトークンが使われる。設定をリセットしても初期値に戻るので、質問の直前に見直す
3. 同意画面では、それぞれ自分のアカウントを選ぶ

ここで確かめられるのは、「ユーザー ID ごとにトークンが分かれ、BigQuery がそのトークンの持ち主の権限で答える」ところまでです。質問した人が本当にその ID の本人かは、このクライアントでは検証していません。そこは手順 6 で検証します。

### 自分に付与した権限で、他の人のトークンを取得できるか検証する

手順 4 で自分に付与した `roles/agentidentity.user` は、トークンを取得する権限です。取得する API はユーザー ID を引数で受け取るので、他の人のトークンも取得できる可能性があります。B が同意したあとに、A の認証情報で調べます。自分の検証用アカウントだけで試します。トークンの値は表示しません。クライアントを動かしていない 1 つ目の端末で実行します。

```bash
uv run python scripts/check_token_access.py \
  "projects/$PROJECT/locations/$LOC/authProviders/bigquery-3lo" "Bさんのユーザー ID" \
  https://www.googleapis.com/auth/bigquery.readonly
```

12/29 は、A の認証情報で B の分も `取得できた` になりました。同意の無い ID では、同意を求める応答が返りました。ロールの付与と削除を繰り返して、どのロールで取得できるかも切り分けました。

| 取得する側のロール | 他の人のトークン |
|---|---|
| オーナー + `agentidentity.admin` + `agentidentity.user` | 取得できた |
| オーナー + `agentidentity.admin` | 403 |
| `agentidentity.user`（ほかは `bigquery.jobUser` だけ） | 取得できた |
| `bigquery.jobUser` だけ | 403 |

`agentidentity.user` をユーザーに付与するのは、その auth provider に同意した全員分のトークンを渡すのと同じです。オーナーと `agentidentity.admin` は、このロールを自分に付与し直せます。削除してもすぐには反映されません。2 回計測すると、削除してから 57〜67 秒後と 64〜84 秒後に 403 に変わり、それまでは取得できました。付与したときも、40 秒ほどは 403 のままでした。

**手順 6 に進まない場合も、検証が終わったら自分のロールを削除します。**

```bash
for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers remove-iam-policy-binding $p --project="$PROJECT" --location="$LOC" \
    --role=roles/agentidentity.user --member="user:$(gcloud config get-value account)"
done
```

Agent Runtime を直接呼び出せる人も、ユーザー ID を自分で指定できます。サンプルクライアントも、Runtime を直接呼び出して ID を渡しています。GE のユーザーには、Runtime を直接呼び出す権限を付与しません。

## 6. GE に登録する

1. `app/.env` の `CONTINUE_URI` を `https://vertexaisearch.cloud.google.com/validateUserId` に変え、同じ ID のまま再デプロイする
2. GE のアプリにエージェントを登録し、ユーザーに共有する（下のコマンド）
3. ユーザーに `roles/discoveryengine.user` を付与する。無いと GE の画面が 403 になる

画面から登録する場合は、[公式の手順](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent)に従います。途中の「Authorizations」は**空のまま**進みます。ツールごとに auth manager が同意を取るためです。

```bash
N=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
BASE="https://discoveryengine.googleapis.com/v1alpha/projects/$N/locations/global/collections/default_collection"
ge() { curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "X-Goog-User-Project: $PROJECT" -H "Content-Type: application/json" "$@"; }

ge "$BASE/engines" | jq -r '.engines[].name | split("/") | last'     # アプリの ID を出す
APP_ID=上で出たID
AGENTS="$BASE/engines/$APP_ID/assistants/default_assistant/agents"

# 登録する。description は、GE がこのエージェントを呼ぶか判断する材料になる
AGENT_ID=$(jq -n --arg e "projects/$PROJECT/locations/$LOC/reasoningEngines/$ENGINE_ID" '{
    displayName: "ge-3lo-lab",
    description: "使う人本人の同意と権限でデータを読み、誰として動いているかと中身を答えるエージェント",
    adkAgentDefinition: {provisionedReasoningEngine: {reasoningEngine: $e}}}' \
  | ge -X POST "$AGENTS" -d @- | jq -r '.name | split("/") | last')

# 共有する。登録した直後の、共有先が空の状態で使う（今ある共有先は上書きされる）
ge "$AGENTS/${AGENT_ID}:getIamPolicy" \
  | jq --arg a "user:$USER_A" --arg b "user:$USER_B" \
    '{policy: {etag, bindings: [{role: "roles/discoveryengine.agentUser", members: [$a, $b]}]}}' \
  | ge -X POST "$AGENTS/${AGENT_ID}:setIamPolicy" -d @-

for u in "$USER_A" "$USER_B"; do
  gcloud projects add-iam-policy-binding "$PROJECT" --condition=None \
    --role=roles/discoveryengine.user --member="user:$u"
done
```

12/29 は、同じ REST の呼び出しで登録・共有しました。上のコマンドは、そのとき使ったスクリプトを短く書き直したものです。そのあと 2 人が GE の Web アプリから同じことを聞いた結果です。

| 見たこと | A | B |
|---|---|---|
| エージェントに届いたユーザー ID（Runtime のセッションの `userId`） | A のメールアドレス | B のメールアドレス |
| 誰として動いている？ | A のメールアドレス | B のメールアドレス |
| `lab_a_only` の `sample` を読んで | 1 行返る | 403 |

ユーザー ID は誰も入力していません。GE が、ログイン中の人のメールアドレスを渡しています。手順 5 のクライアントで済ませた同意は ID が違うので使われず、2 人とも同意し直しました。同意が済むと、質問を送り直さなくても返事が出ます。

`CONTINUE_URI` を GE 用に変えると、手順 5 のクライアントでは新しい同意を完了できなくなるはずです。

GE のアプリが要ります。12/29 は無料トライアル（50 席・約 1 か月）を使いました。トライアルは Gemini Enterprise の「アプリ」の画面から開始でき、「プランとお支払い」には有料プランしか出ません。開始するとアプリも 1 つ作成されます。終了後に課金されるかは、公式文書で見つけられませんでした。

## トラブルシューティング

| 症状 | 確認・対処 |
|---|---|
| `authProviders.retrieveCredentials` の 403 | 手順 4 の付与。エージェントと、ローカルで試すなら自分の両方 |
| GE でツールは呼ばれるのに返事が出ない | Runtime のログで `credentials:retrieve` の 500 を探す。12/29 に、時間をあけた最初の質問で BigQuery のトークンの取得が 1 回だけ 500 になり、返事が出ないまま止まった。約 2 分後に送り直すと通った。原因は分かっていない |
| 同意画面で redirect_uri のエラー | OAuth アプリのリダイレクト URI が手順 1 の URI と一致しているか |
| 同意したのにまた求められる | Google は `access_type=offline`、Jira は `offline_access` があるか |
| BigQuery が 403 | 本人の権限が無い。**本人の権限どおりに拒否されている** |
| Atlassian の同意画面で「Access denied」「requires access to a Jira site」と出る | Jira のサイトをブラウザで開く。「Product has been deactivated」なら Reactivate を押す。12/29 はこれが原因で、手続きのあと数分で開けるようになった。そのあと GE で質問を送り直す |

## クリーンアップ

先に、ユーザーの同意を取り消し、auth provider とエージェントの権限を削除します。`ID` は手順 4 のコマンドで再取得できます。エージェントを削除したあとは取得できません。

```bash
# USER_ID はエージェントを使ったときのユーザー ID。GE ではメールアドレス、手順 5 のクライアントでは入力値
for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers revoke-authorization $p --user-id="$USER_ID" --project="$PROJECT" --location="$LOC"
done

for p in bigquery-3lo github-3lo jira-3lo; do
  gcloud agent-identity auth-providers delete $p --project="$PROJECT" --location="$LOC"
done
gcloud projects remove-iam-policy-binding "$PROJECT" --condition=None \
  --role=roles/serviceusage.serviceUsageConsumer --member="principal://$ID"
```

比較用のデータと権限も削除します。

```bash
bq --project_id="$PROJECT" rm -r --dataset lab_a_only   # 中のテーブルごと削除される。確認が出る
for u in "$USER_A" "$USER_B"; do
  gcloud projects remove-iam-policy-binding "$PROJECT" --condition=None \
    --role=roles/bigquery.jobUser --member="user:$u"
  gcloud projects remove-iam-policy-binding "$PROJECT" --condition=None \
    --role=roles/discoveryengine.user --member="user:$u"
done
```

デプロイ用の ADC を取り消します。残すと、このファイルを読める人が自分の権限で Google Cloud を操作できます。

```bash
CLOUDSDK_CONFIG=~/.config/gcloud-lab gcloud auth application-default revoke
unset GOOGLE_APPLICATION_CREDENTIALS GOOGLE_CLOUD_QUOTA_PROJECT
```

残りはコンソールから削除します。

- GE: 登録したエージェント、アプリ、トライアル
- Agent Runtime: エージェント
- Google・GitHub・Atlassian: OAuth アプリ。ユーザー側の「連携中のアプリ」の許可も取り消す
- ローカル: `~/ge-3lo-client`

検証用のプロジェクトごと削除すると、Google Cloud 側のリソースはまとめて削除されます。GitHub・Atlassian の OAuth アプリと、ローカルの ADC は残ります。

同意を取り消しても、それまでに読んだ結果は会話の履歴に残るはずです。エージェントを削除するときに、会話の履歴（セッション）も削除されたかを確認します。

削除した auth provider の名前は 30 日ほど使えません。

## 未検証の項目

- 定期実行のように本人がいない場面で、同意やトークンの更新がどう動くか
- 新しい版の Gemini Enterprise でも同じ手順が使えるか。参照した GE の文書は「classic」と表示されています
- Atlassian の MCP サーバーは、自分で登録した 3LO アプリをまだ受け付けていません（要望 ROVO-870、12/11 時点で未対応）。そのため Jira は REST API を直接呼んでいます

## 参考資料

- [3LO と auth manager](https://docs.cloud.google.com/iam/docs/auth-with-3lo-v2)
- [auth-providers create のオプション](https://docs.cloud.google.com/sdk/gcloud/reference/agent-identity/auth-providers/create)
- [ADK エージェントを GE に登録する](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent)
- [GitHub で試す公式の演習](https://codelabs.developers.google.com/agent-identity-auth-manager?hl=en)
- [BigQuery の jobs.query](https://docs.cloud.google.com/bigquery/docs/reference/rest/v2/jobs/query)、[SESSION_USER](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/security_functions)
- [Google の OAuth の対象とテスト中の有効期限](https://support.google.com/cloud/answer/15549945)
- [GitHub の OAuth スコープ](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)
- [Atlassian の 3LO](https://developer.atlassian.com/cloud/confluence/oauth-2-3lo-apps/)、[Jira の課題検索](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/)、[ROVO-870](https://jira.atlassian.com/browse/ROVO-870)

## ライセンス

[MIT](LICENSE)
