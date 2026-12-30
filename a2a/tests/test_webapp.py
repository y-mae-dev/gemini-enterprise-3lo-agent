import json

import httpx
import pytest
from fastapi.testclient import TestClient

from webapp import a2a_client as a2a
from webapp import main

ORIGIN = {"origin": main.BASE_URL}
CONFIG = {"credentialKey": "k", "exchangedAuthCredential": {"oauth2": {"authUri": "https://accounts.google.com/o/x", "nonce": "n"}}}
WAITING = {"id": "t", "contextId": "c", "status": {"state": "TASK_STATE_AUTH_REQUIRED", "message": {"parts": [
    {"data": {"id": "call", "name": "adk_request_credential", "args": {"authConfig": CONFIG}}}]}}}
DONE = {"id": "t", "contextId": "c", "status": {"state": "TASK_STATE_COMPLETED"},
        "artifacts": [{"parts": [{"text": "1 行"}]}]}


@pytest.fixture
def client(monkeypatch):
    main.sessions.clear()
    monkeypatch.setenv("A2A_BASE_URL", "https://a2a.example/a2a")
    monkeypatch.setenv("AUTH_PROVIDER", "projects/p/locations/l/authProviders/x")
    main.sessions["sid"] = {"email": "a@example.com", "access_token": "ya29.SECRET", "expires": 9e12}
    c = TestClient(main.app, base_url=main.BASE_URL)
    c.cookies.set(main.COOKIE, "sid")
    return c


def test_login_required(client):
    client.cookies.clear()
    assert client.post("/ask", json={"text": "x"}, headers=ORIGIN).status_code == 401


def test_other_site_rejected(client):
    assert client.post("/ask", json={"text": "x"}, headers={"origin": "https://evil.example"}).status_code == 403


def test_callback_rejects_wrong_state(client):
    main.sessions["sid"] = {"state": "right", "verifier": "v", "expires": 9e12}
    assert client.get("/callback?code=x&state=wrong").status_code == 400


def test_consent_then_resume(client, monkeypatch):
    sent, finalized, replies = [], [], [WAITING, DONE]

    async def send(_c, _base, body, h):
        sent.append((body, h))
        return replies.pop(0)

    async def post(self, url, **kw):
        finalized.append((url, kw["json"]))
        return httpx.Response(200, json={})

    monkeypatch.setattr(a2a, "send", send)
    r = client.post("/ask", json={"text": "読んで"}, headers=ORIGIN)
    assert r.json() == {"consent_url": "https://accounts.google.com/o/x", "context_id": "c"}
    assert client.post("/resume", headers=ORIGIN).status_code == 409
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert client.get("/commit?user_id_validation_state=v&auth_provider_name=other").status_code == 400
    assert client.get("/commit?user_id_validation_state=v&auth_provider_name=projects/p/locations/l/authProviders/x", follow_redirects=False).headers["location"] == main.BASE_URL + "/consented"
    # 同意を確定する ID は、画面からの値ではなくログイン中の本人
    assert finalized[0][1] == {"userId": "a@example.com", "userIdValidationState": "v", "consentNonce": "n"}
    assert client.post("/resume", headers=ORIGIN).json()["answer"] == "1 行"
    m = sent[1][0]["message"]
    assert (m["taskId"], m["parts"][0]["data"]["id"], m["parts"][0]["metadata"]["adk_type"]) == ("t", "call", "function_response")
    assert sent[0][1]["Authorization"] == "Bearer ya29.SECRET"


def test_invoker_token_is_separate_from_user_token():
    h = a2a.headers({"access_token": "ya29.SECRET"}, invoker_token="APP")
    assert h["Authorization"] == "Bearer ya29.SECRET" and h["X-Serverless-Authorization"] == "Bearer APP"


def test_expired_session_rejected(client):
    main.sessions["sid"]["expires"] = 0
    assert client.get("/me").status_code == 401


def test_logout_needs_same_origin(client):
    assert client.post("/logout", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/logout", headers=ORIGIN).status_code == 200
    assert main.sessions == {}


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://evil.example/", "https://accounts.google.com.evil.example/",
                                 "https://accounts.google.com@evil.example/", "http://accounts.google.com/"])
def test_consent_url_must_be_google(client, monkeypatch, url):
    async def send(*a):
        return json.loads(json.dumps(WAITING).replace("https://accounts.google.com/o/x", url))

    monkeypatch.setattr(a2a, "send", send)
    r = client.post("/ask", json={"text": "x"}, headers=ORIGIN)
    assert r.status_code == 502 and "consent_url" not in r.json()


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "x" * 2001}, {"text": "x", "context_id": "../a"}, {}])
def test_bad_input_rejected(client, body):
    assert client.post("/ask", json=body, headers=ORIGIN).status_code == 422


def test_unknown_host_rejected(client):
    assert client.get("/me", headers={"host": "evil.example"}).status_code == 400


def test_tokens_never_reach_browser(client, monkeypatch):
    async def send(*a):
        return DONE

    monkeypatch.setattr(a2a, "send", send)
    monkeypatch.setenv("INVOKER_TOKEN", "INVOKER")
    for r in (client.get("/me"), client.post("/ask", json={"text": "x"}, headers=ORIGIN)):
        assert "ya29" not in r.text and "INVOKER" not in r.text


def test_running_as_ignores_model_text():
    tool = {"data": {"response": {"running_as": "a@example.com"}}, "metadata": {"adk_type": "function_response"}}
    fake = {"text": "running_as: b@example.com"}
    assert a2a.running_as({"history": [{"parts": [tool]}], "artifacts": [{"parts": [fake]}]}) == "a@example.com"
    assert a2a.running_as(DONE) is None
