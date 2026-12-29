"""接続先の API を呼ぶ共通部分。トークンは戻り値にもログにも出さない。"""

from typing import Any

import httpx
from google.adk.auth.auth_credential import AuthCredential

TIMEOUT = 30


def user_token(credential: AuthCredential) -> str:
    """auth manager が返した、使う人本人のトークンを取り出す。"""
    http = credential.http if credential else None
    token = http.credentials.token if http and http.credentials else None
    if not token:
        raise RuntimeError("本人のトークンがありません")
    return token


async def call(method: str, url: str, token: str, *, cert=None, **kwargs) -> dict[str, Any]:
    """API を 1 回呼ぶ。失敗しても例外にせず、HTTP ステータスと相手の説明を返す。"""
    headers = {"Accept": "application/json", **kwargs.pop("headers", {}), "Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, cert=cert) as client:
            r = await client.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "error": type(e).__name__}
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.is_success:
        return {"ok": True, "status": r.status_code, "body": body}
    return {"ok": False, "status": r.status_code, "error": _message(body) or r.reason_phrase}


def _message(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    if body.get("errorMessages"):
        return "; ".join(map(str, body["errorMessages"]))[:300]
    return str(body.get("message") or err or "")[:300]


def failure(result: dict[str, Any]) -> dict[str, Any]:
    return {k: result[k] for k in ("ok", "status", "error")}
