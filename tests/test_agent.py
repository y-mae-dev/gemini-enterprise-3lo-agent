"""認可サービスと各 API を偽物に差し替え、ADK の実行経路をそのまま通して確かめる。"""

import asyncio
import json

import httpx
import pytest
from google.adk.apps import App
from google.adk.integrations.agent_identity._agent_identity_credentials_provider import (
    _AgentIdentityCredentialsProvider,
)
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.cloud.agentidentitycredentials_v1 import RetrieveCredentialsResponse
from google.genai import types

from app.agent import build_agent
from app.settings import load_settings
from app.targets import bigquery

EUC = "adk_request_credential"


class FakeAuthManager:
    """人と接続先の組ごとに同意を持つ。"""

    def __init__(self):
        self.consented, self.requests = set(), []

    def retrieve_credentials(self, req):
        target = req.auth_provider.rsplit("/", 1)[-1].removesuffix("-3lo")
        self.requests.append((req.user_id, target, list(req.scopes), req.continue_uri))
        if (req.user_id, target) in self.consented:
            return RetrieveCredentialsResponse(
                success={"header": "Authorization: Bearer", "token": f"tok-{req.user_id}-{target}"})
        return RetrieveCredentialsResponse(uri_consent_required={
            "authorization_uri": f"https://consent.test/{target}/{req.user_id}", "consent_nonce": "n"})


class FakeApis:
    def __init__(self):
        self.calls, self.status = [], 200

    def __call__(self, req):
        token = req.headers["authorization"].removeprefix("Bearer ")
        self.calls.append((req.url.host, req.url.path, token))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "Access Denied"}})
        p, who = req.url.path, token.split("-")[1] if "-" in token else token
        if p.endswith("/queries"):
            body = {"jobComplete": True, "rows": [{"f": [{"v": who}]}]}
        elif p == "/user":
            body = {"login": who}
        elif p.endswith("accessible-resources"):
            body = [{"id": "c1", "name": "site", "scopes": ["read:jira-work"]}]
        elif p.endswith("/myself"):
            body = {"displayName": who}
        else:
            raise AssertionError(p)
        return httpx.Response(200, json=body)


class ScriptedLlm(BaseLlm):
    """最後の発言に書かれたツールを呼び、結果が返ったらそのまま答える。"""

    async def generate_content_async(self, llm_request, stream=False):
        last = llm_request.contents[-1].parts
        done = [p.function_response.response for p in last if p.function_response]
        if done:
            parts = [types.Part(text=json.dumps(done, ensure_ascii=False))]
        else:
            parts = [types.Part(function_call=types.FunctionCall(name=n, args={})) for n in last[-1].text.split()]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


@pytest.fixture
def lab(monkeypatch):
    auth, apis = FakeAuthManager(), FakeApis()
    monkeypatch.setattr(_AgentIdentityCredentialsProvider, "_get_client", lambda self: auth)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(apis), timeout=kw.get("timeout")))
    monkeypatch.setattr(bigquery, "_agent_token", lambda: "x-agent-x")
    s = load_settings({"LAB_PROJECT": "p", "TARGETS": "bigquery,github,jira"})
    runner = InMemoryRunner(app=App(name="app", root_agent=build_agent(s, ScriptedLlm(model="fake"))))
    runner.auto_create_session = True

    async def send(user, message, session="s"):
        if isinstance(message, str):
            message = types.Part(text=message)
        events = [e async for e in runner.run_async(
            user_id=user, session_id=session, new_message=types.Content(role="user", parts=[message]))]
        asks = [c for e in events for c in e.get_function_calls() if c.name == EUC]
        text = "".join(p.text or "" for e in events if e.content for p in e.content.parts or [])
        return asks, text

    return auth, apis, send


def uri(ask):
    cred = ask.args["authConfig"]["exchangedAuthCredential"]
    return cred["oauth2"]["authUri"]


async def test_no_api_call_before_consent_and_only_used_target_is_asked(lab):
    auth, apis, send = lab
    asks, _ = await send("alice", "bigquery_whoami")
    assert [uri(a) for a in asks] == ["https://consent.test/bigquery/alice"]
    assert apis.calls == []
    assert {t for _, t, *_ in auth.requests} == {"bigquery"}


@pytest.mark.parametrize("target,host", [
    ("bigquery", "bigquery.googleapis.com"), ("github", "api.github.com"), ("jira", "api.atlassian.com")])
async def test_resume_after_consent_sends_only_that_users_token(lab, target, host):
    auth, apis, send = lab
    asks, _ = await send("alice", f"{target}_whoami")
    auth.consented.add(("alice", target))
    resume = types.Part(function_response=types.FunctionResponse(
        id=asks[0].id, name=EUC, response=asks[0].args["authConfig"]))
    again, text = await send("alice", resume)
    assert again == []
    assert '"running_as": "alice"' in text
    assert {(h, t) for h, _, t in apis.calls} == {(host, f"tok-alice-{target}")}


async def test_another_user_is_asked_again(lab):
    auth, apis, send = lab
    auth.consented.add(("alice", "bigquery"))
    asks, text = await send("alice", "bigquery_whoami", "a")
    assert asks == [] and "alice" in text
    before = len(apis.calls)
    asks, _ = await send("bob", "bigquery_whoami", "b")
    assert [uri(a) for a in asks] == ["https://consent.test/bigquery/bob"]
    assert len(apis.calls) == before


async def test_consent_urls_do_not_mix_when_users_ask_at_once(lab):
    _, _, send = lab
    users = [f"u{i}" for i in range(20)]
    results = await asyncio.gather(*(send(u, "bigquery_whoami", u) for u in users))
    assert [uri(asks[0]) for asks, _ in results] == [f"https://consent.test/bigquery/{u}" for u in users]


async def test_forbidden_is_reported_without_leaking_token(lab):
    auth, apis, send = lab
    auth.consented.add(("alice", "bigquery"))
    apis.status = 403
    _, text = await send("alice", "bigquery_whoami")
    assert "403" in text and "Access Denied" in text and "tok-" not in text


async def test_agent_identity_is_separate_from_user(lab):
    auth, apis, send = lab
    auth.consented.add(("alice", "bigquery"))
    _, text = await send("alice", "bigquery_whoami bigquery_whoami_as_agent")
    assert '"running_as": "alice"' in text and '"running_as": "agent"' in text


async def test_table_name_cannot_change_the_path(lab):
    _, apis, _ = lab
    read = bigquery.build(load_settings({"LAB_PROJECT": "p"}))[0][2]
    assert (await read("ds", "../../x", None))["ok"] is False
    assert apis.calls == []


@pytest.mark.parametrize("env", [
    {}, {"LAB_PROJECT": "p", "TARGETS": "slack"}, {"LAB_PROJECT": "p", "LAB_LOCATION": "global"},
    {"LAB_PROJECT": "p", "JIRA_PROJECT": 'X" OR 1'}])
def test_bad_settings_stop_at_startup(env):
    with pytest.raises(ValueError):
        load_settings(env)
