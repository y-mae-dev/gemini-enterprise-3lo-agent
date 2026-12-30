"""Google でログインした本人として A2A エージェントを呼ぶ API。

画面は ui/（Next.js）が 8600 番で出し、ここへ中継する。トークンとシークレットはこのプロセスだけが持つ。
"""

import base64
import hashlib
import os
import secrets
import time
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import a2a_client as a2a

BASE_URL = "http://localhost:8600"
SCOPES = "openid email https://www.googleapis.com/auth/cloud-platform"
FINALIZE = "https://agentidentitycredentials.googleapis.com/v1"
COOKIE = "lab_session"
SESSION_SECONDS = 3600  # アクセストークンの有効期間に合わせる
LOGIN_SECONDS = 600

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
# トークンはサーバーのメモリにだけ置き、ブラウザには推測できないセッション ID だけを渡す
sessions: dict[str, dict] = {}


class Question(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    # 検証用: ほかの人の会話の ID を指定したとき、誰のトークンが使われるかを見る
    context_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9A-Za-z-]{0,64}$")] = ""


def new_session(seconds: int, **values) -> str:
    now = time.time()
    for k in [k for k, v in sessions.items() if v["expires"] < now]:
        del sessions[k]
    sid = secrets.token_urlsafe(32)
    sessions[sid] = {"expires": now + seconds, **values}
    return sid


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"{name} が空です")
    return value


def current(request: Request) -> dict:
    s = sessions.get(request.cookies.get(COOKIE, ""))
    if not s or "email" not in s or s["expires"] < time.time():
        raise HTTPException(401, "ログインしてください")
    return s


def same_origin(request: Request) -> None:
    if request.headers.get("origin") != BASE_URL:
        raise HTTPException(403, "別のサイトからの操作は受け付けません")


def set_cookie(response, sid: str):
    response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", max_age=SESSION_SECONDS)
    return response


@app.get("/login")
async def login():
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    sid = new_session(LOGIN_SECONDS, state=state, verifier=verifier)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return set_cookie(RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": env("WEB_CLIENT_ID"), "redirect_uri": f"{BASE_URL}/callback", "response_type": "code",
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account",
    })), sid)


@app.get("/callback")
async def callback(request: Request, code: str = "", state: str = ""):
    s = sessions.pop(request.cookies.get(COOKIE, ""), None)
    if not s or s["expires"] < time.time() or not code or not secrets.compare_digest(s.get("state", ""), state):
        raise HTTPException(400, "ログインをやり直してください")
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post("https://oauth2.googleapis.com/token", data={
            "client_id": env("WEB_CLIENT_ID"), "client_secret": env("WEB_CLIENT_SECRET"), "code": code,
            "code_verifier": s["verifier"], "grant_type": "authorization_code",
            "redirect_uri": f"{BASE_URL}/callback"})
    if r.status_code != 200:
        raise HTTPException(502, "トークンを取得できませんでした")
    tok = r.json()
    claims = await run_in_threadpool(
        id_token.verify_oauth2_token, tok["id_token"], GoogleRequest(), env("WEB_CLIENT_ID"))
    if not claims.get("email_verified"):
        raise HTTPException(403, "確認済みのメールアドレスではありません")
    # ログイン前の ID を使い回さない
    sid = new_session(SESSION_SECONDS, email=claims["email"], access_token=tok["access_token"])
    return set_cookie(RedirectResponse(BASE_URL), sid)


@app.post("/logout")
async def logout(request: Request):
    same_origin(request)
    sessions.pop(request.cookies.get(COOKIE, ""), None)
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE)
    return r


async def run(s: dict, body: dict) -> JSONResponse:
    async with httpx.AsyncClient() as c:
        try:
            task = await a2a.send(c, env("A2A_BASE_URL"), body,
                                  a2a.headers(s, os.environ.get("INVOKER_TOKEN", "")))
        except httpx.HTTPStatusError as e:
            return JSONResponse({"error": f"エージェントが HTTP {e.response.status_code} を返しました"}, 502)
        except httpx.HTTPError:
            return JSONResponse({"error": "エージェントに接続できませんでした"}, 502)
    s["context_id"] = task.get("contextId")
    s["pending"] = a2a.find_consent(task)
    if s["pending"]:
        # 応答に入っていた URL を、そのままリンクにしない
        url = urlsplit(s["pending"]["auth_uri"])
        if (url.scheme, url.netloc) != ("https", "accounts.google.com"):
            s["pending"] = None
            return JSONResponse({"error": "同意画面の URL が Google のものではありません"}, 502)
        return JSONResponse({"consent_url": s["pending"]["auth_uri"], "context_id": s["context_id"]})
    return JSONResponse({"answer": a2a.answer_text(task), "state": task["status"]["state"],
                         "agent_user_id": (task.get("metadata") or {}).get("adk_user_id"),
                         "bigquery_user": a2a.running_as(task),
                         "context_id": s["context_id"]})


@app.post("/ask")
async def ask(request: Request, q: Question):
    same_origin(request)
    s = current(request)
    return await run(s, a2a.text_message(q.text, q.context_id or s.get("context_id")))


@app.get("/commit")
async def commit(request: Request, user_id_validation_state: str, auth_provider_name: str):
    """同意画面から戻ってきた人が、同意を始めた本人であることを auth manager に確かめてもらう。"""
    s = current(request)
    pending = s.get("pending")
    expected = env("AUTH_PROVIDER")
    if not pending or auth_provider_name != expected:
        raise HTTPException(400, "待っている同意がありません")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{FINALIZE}/{expected}/credentials:finalize", json={
            "userId": s["email"], "userIdValidationState": user_id_validation_state,
            "consentNonce": pending["nonce"]})
    if r.status_code != 200:
        raise HTTPException(502, f"同意を確定できませんでした（HTTP {r.status_code}）")
    pending["finalized"] = True
    return RedirectResponse(f"{BASE_URL}/consented")


@app.post("/resume")
async def resume(request: Request):
    same_origin(request)
    s = current(request)
    pending = s.get("pending")
    if not pending or not pending.get("finalized"):
        raise HTTPException(409, "まだ同意が済んでいません")
    return await run(s, a2a.resume_message(pending))


@app.get("/me")
async def me(request: Request):
    return {"email": current(request)["email"]}
