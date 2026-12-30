import httpx
import pytest
from starlette.testclient import TestClient

from server import caller, main

OK = {"aud": "good", "email": "a@example.com", "email_verified": "true"}
MSG = {"message": {"messageId": "m", "role": "ROLE_USER", "parts": [{"text": "x"}]}}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ALLOWED_AUDIENCES", "good")
    return TestClient(main.app, raise_server_exceptions=False)


def info(monkeypatch, body, status=200):
    monkeypatch.setattr(caller.httpx, "post", lambda *a, **k: httpx.Response(status, json=body))
    monkeypatch.setattr(caller.verify, "__defaults__", (caller.httpx.post,))


def test_card_needs_no_caller(client):
    r = client.get("/.well-known/agent-card.json")
    assert r.status_code == 200 and r.json()["name"] == "ge-3lo-a2a"


@pytest.mark.parametrize("method,path", [
    ("POST", "/a2a/message:send"), ("POST", "/a2a/v1/message:send"), ("GET", "/a2a/tasks/t"),
    ("GET", "/a2a/v1/tasks/t"), ("POST", "/a2a/message:stream"), ("POST", "/a2a"), ("GET", "/not-there")])
@pytest.mark.parametrize("header,body,status", [
    (None, OK, 200), ("Basic x", OK, 200), ("Bearer t", {**OK, "aud": "other"}, 200),
    ("Bearer t", {**OK, "email_verified": "false"}, 200), ("Bearer t", {}, 400)])
def test_rejects_with_401(client, monkeypatch, method, path, header, body, status):
    info(monkeypatch, body, status)
    r = client.request(method, path, json=MSG, headers={"Authorization": header} if header else {})
    assert r.status_code == 401


def test_caller_cannot_be_chosen_by_request(client, monkeypatch):
    """本文やほかのヘッダーで名乗っても、ユーザー ID はトークンの持ち主になる。"""
    info(monkeypatch, OK)
    seen = []

    async def execute(self, context, queue):
        seen.append(context.call_context.user.user_name)
        raise RuntimeError("ここまで")

    monkeypatch.setattr(main.A2aAgentExecutor, "execute", execute)
    body = {"message": {**MSG["message"], "metadata": {"user_id": "b@example.com"}, "contextId": "someone-elses"}}
    client.post("/a2a/message:send", json=body, headers={
        "Authorization": "Bearer t", "A2A-Version": "1.0", "X-User-Id": "b@example.com"})
    assert seen == ["a@example.com"]


def test_jsonrpc_caller_is_token_owner(client, monkeypatch):
    """GE が使う JSON-RPC（0.3）でも、ユーザー ID はトークンの持ち主になる。"""
    info(monkeypatch, OK)
    seen = []

    async def execute(self, context, queue):
        seen.append(context.call_context.user.user_name)
        raise RuntimeError("ここまで")

    monkeypatch.setattr(main.A2aAgentExecutor, "execute", execute)
    client.post("/a2a", headers={"Authorization": "Bearer t", "X-User-Id": "b@example.com"}, follow_redirects=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"message": {
            "kind": "message", "messageId": "m", "role": "user", "contextId": "someone-elses",
            "metadata": {"user_id": "b@example.com"}, "parts": [{"kind": "text", "text": "x"}]}}})
    assert seen == ["a@example.com"]
