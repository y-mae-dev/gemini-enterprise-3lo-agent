"""BigQuery を使う人本人の権限で読む。比べるために、エージェント自身の ID でも 1 つだけ呼ぶ。"""

import asyncio
import os
import re

import google.auth
import google.auth.transport.requests
from google.adk.auth.auth_credential import AuthCredential

from ..http import call, failure, user_token
from ..settings import Settings

SCOPES = ["https://www.googleapis.com/auth/bigquery.readonly"]
API = "https://bigquery.googleapis.com/bigquery/v2"
# エージェント固有の ID のトークンは証明書つきの経路でないと 401 になる（2026-10-31 に別のエージェントで実測）
MTLS_API = "https://bigquery.mtls.googleapis.com/bigquery/v2"
CERT_DIR = "/var/run/secrets/workload-spiffe-credentials"
CERT = (f"{CERT_DIR}/certificates.pem", f"{CERT_DIR}/private_key.pem")
WHOAMI = {"query": "SELECT SESSION_USER() AS me", "useLegacySql": False, "maximumBytesBilled": "10485760"}


def _agent_token() -> str:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def _me(result: dict) -> dict:
    if not result["ok"]:
        return failure(result)
    rows = result["body"].get("rows")
    if not rows:
        return {"ok": False, "status": result["status"], "error": "クエリがまだ終わっていません"}
    return {"ok": True, "running_as": rows[0]["f"][0]["v"]}


def build(s: Settings) -> tuple[list, list]:
    """(本人のトークンで動くツール, 同意のいらないツール) を返す。"""
    base = f"/projects/{s.project}"

    async def bigquery_whoami(credential: AuthCredential) -> dict:
        """BigQuery が、使う人本人の接続を誰と見ているかを返す。"""
        return _me(await call("POST", f"{API}{base}/queries", user_token(credential), json=WHOAMI))

    async def bigquery_list_tables(credential: AuthCredential) -> dict:
        """使う人本人に見えるデータセットとテーブルを一覧する。"""
        token = user_token(credential)
        r = await call("GET", f"{API}{base}/datasets", token, params={"maxResults": 50})
        if not r["ok"]:
            return failure(r)
        out = {}
        for d in r["body"].get("datasets", []):
            ds = d["datasetReference"]["datasetId"]
            t = await call("GET", f"{API}{base}/datasets/{ds}/tables", token, params={"maxResults": 50})
            out[ds] = [x["tableReference"]["tableId"] for x in t["body"].get("tables", [])] if t["ok"] else failure(t)
        return {"ok": True, "datasets": out}

    async def bigquery_read_table(dataset: str, table: str, credential: AuthCredential) -> dict:
        """使う人本人の権限で、テーブルの先頭 5 行を読む。

        Args:
          dataset: データセット名
          table: テーブル名
        """
        if not (re.fullmatch(r"\w+", dataset, re.A) and re.fullmatch(r"[\w-]+", table, re.A)):
            return {"ok": False, "status": None, "error": "データセット名かテーブル名の形が正しくありません"}
        r = await call("GET", f"{API}{base}/datasets/{dataset}/tables/{table}/data",
                       user_token(credential), params={"maxResults": 5})
        if not r["ok"]:
            return failure(r)
        return {"ok": True, "rows": [[c.get("v") for c in row["f"]] for row in r["body"].get("rows", [])]}

    async def bigquery_whoami_as_agent() -> dict:
        """比較用。エージェント自身の ID で BigQuery に聞く。使う人の権限は使わない。"""
        try:
            token = await asyncio.to_thread(_agent_token)
        except Exception as e:  # 手元に認証情報が無いときも、会話は止めない
            return {"ok": False, "status": None, "error": f"エージェントの認証情報なし: {type(e).__name__}"}
        r = await call("POST", f"{API}{base}/queries", token, json=WHOAMI)
        if r["status"] == 401 and os.path.exists(CERT[0]):
            r = await call("POST", f"{MTLS_API}{base}/queries", token, cert=CERT, json=WHOAMI)
        return _me(r)

    return [bigquery_whoami, bigquery_list_tables, bigquery_read_table], [bigquery_whoami_as_agent]
