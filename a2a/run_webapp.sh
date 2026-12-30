#!/bin/bash
# Web アプリの API（8601）と画面（8600）を起動する。Ctrl+C で両方止まる
set -euo pipefail
cd "$(dirname "$0")"
: "${WEB_CLIENT_ID:?}" "${WEB_CLIENT_SECRET:?}" "${A2A_BASE_URL:?}" "${AUTH_PROVIDER:?}"
INVOKER_TOKEN=$(gcloud auth print-identity-token) # Cloud Run の IAM 認証に使うトークン。1 時間で切れる
export INVOKER_TOKEN
trap 'kill 0' EXIT
uv run uvicorn webapp.main:app --host 127.0.0.1 --port 8601 --no-access-log &
# シークレットとトークンは API だけに渡す
env -u WEB_CLIENT_SECRET -u INVOKER_TOKEN npm --prefix ui run -s start &
wait
