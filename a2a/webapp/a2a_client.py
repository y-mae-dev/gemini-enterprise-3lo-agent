"""A2A エージェントを、本人のアクセストークンで呼ぶ。"""

import uuid

import httpx

CREDENTIAL_CALL = "adk_request_credential"


def headers(session: dict, invoker_token: str = "") -> dict:
    h = {"Authorization": f"Bearer {session['access_token']}", "A2A-Version": "1.0"}
    if invoker_token:
        # Cloud Run はこのヘッダーで IAM 認証を行い、Authorization はエージェントまで届く
        h["X-Serverless-Authorization"] = f"Bearer {invoker_token}"
    return h


def text_message(text: str, context_id: str | None = None) -> dict:
    m = {"messageId": str(uuid.uuid4()), "role": "ROLE_USER", "parts": [{"text": text}]}
    if context_id:
        m["contextId"] = context_id
    return {"message": m}


def resume_message(pending: dict) -> dict:
    """同意が済んだことを、止まっているタスクに伝える。"""
    return {"message": {
        "messageId": str(uuid.uuid4()),
        "role": "ROLE_USER",
        "taskId": pending["task_id"],
        "contextId": pending["context_id"],
        "parts": [{
            "data": {"id": pending["call_id"], "name": CREDENTIAL_CALL, "response": pending["auth_config"]},
            "metadata": {"adk_type": "function_response"},
        }],
    }}


def find_consent(task: dict) -> dict | None:
    """タスクが同意待ちなら、同意画面の URL と、再開に使う値を返す。"""
    status = task.get("status") or {}
    if status.get("state") != "TASK_STATE_AUTH_REQUIRED":
        return None
    for part in (status.get("message") or {}).get("parts", []):
        data = part.get("data") or {}
        if data.get("name") != CREDENTIAL_CALL:
            continue
        config = data["args"]["authConfig"]
        oauth2 = config["exchangedAuthCredential"]["oauth2"]
        return {
            "task_id": task["id"], "context_id": task["contextId"], "call_id": data["id"],
            "auth_config": config, "auth_uri": oauth2["authUri"], "nonce": oauth2["nonce"],
        }
    return None


def running_as(task: dict) -> str | None:
    """BigQuery が答えた実行者。モデルの文章ではなく、ツールの結果から読む。"""
    found = None
    messages = [*(task.get("history") or []), *(task.get("artifacts") or [])]
    for part in (p for m in messages for p in m.get("parts", [])):
        if (part.get("metadata") or {}).get("adk_type") == "function_response":
            response = (part.get("data") or {}).get("response")
            if isinstance(response, dict) and isinstance(response.get("running_as"), str):
                found = response["running_as"]
    return found


def answer_text(task: dict) -> str:
    parts = [p for a in task.get("artifacts") or [] for p in a.get("parts", [])]
    parts = parts or ((task.get("status") or {}).get("message") or {}).get("parts", [])
    return "\n".join(p["text"] for p in parts if p.get("text"))


async def send(client: httpx.AsyncClient, base: str, body: dict, h: dict) -> dict:
    r = await client.post(f"{base}/message:send", json=body, headers=h, timeout=120)
    r.raise_for_status()
    return r.json()["task"]
