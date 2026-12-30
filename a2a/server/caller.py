"""A2A の呼び出し元を、Authorization ヘッダーのアクセストークンで確かめる。"""

import logging
import os

import httpx
from a2a.auth.user import User
from a2a.server.routes.common import DefaultServerCallContextBuilder

TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
log = logging.getLogger("a2a_caller")


class VerifiedUser(User):
    def __init__(self, email: str):
        self._email = email

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def user_name(self) -> str:
        return self._email


def verify(token: str, audiences: set[str], post=httpx.post) -> str | None:
    """有効で、許可したアプリ向けのトークンなら、確認済みのメールアドレスを返す。"""
    try:
        r = post(TOKENINFO, data={"access_token": token}, timeout=10)
    except httpx.HTTPError as e:
        log.warning("tokeninfo に接続できない: %s", type(e).__name__)
        return None
    if r.status_code != 200:
        return None
    info = r.json()
    # ほかのアプリ向けに発行されたトークンを受け付けない
    if info.get("aud") not in audiences:
        return None
    if str(info.get("email_verified")).lower() != "true":
        return None
    return info.get("email") or None


def caller_email(request) -> str | None:
    """Authorization のトークンを確かめ、本人のメールアドレスを返す。確かめられなければ None。"""
    audiences = {a for a in os.environ.get("ALLOWED_AUDIENCES", "").split(",") if a}
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    email = verify(token, audiences) if scheme.lower() == "bearer" and token else None
    if not email:
        log.warning("呼び出し元を確認できないため、401 を返す")
    return email


class ScopeCallContextBuilder(DefaultServerCallContextBuilder):
    """ミドルウェアで確認した本人のメールアドレスを、ADK のユーザー ID にする。

    認証済みのユーザーを渡さないと、ADK は会話の ID からユーザー ID を作る。その場合、
    会話の ID を知っているほかのユーザーの質問にも、同意した人のトークンが使われる。
    """

    def build_user(self, request) -> User:
        return VerifiedUser(request.scope["caller_email"])
