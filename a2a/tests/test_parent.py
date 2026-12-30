import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from parent_agent import agent as parent
from parent_agent.agent import build_agent
from tests.test_webapp import WAITING


class FakeLlm(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request, stream=False):
        call = types.FunctionCall(name="transfer_to_agent", args={"agent_name": "bigquery_reader"})
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


@pytest.fixture
def child():
    seen = []
    task = json.loads(json.dumps(WAITING))
    task["status"]["message"].update(role="agent", messageId="m", kind="message", content=None)
    part = {**task["status"]["message"].pop("parts")[0]["data"]}
    task["status"] = {"state": "TASK_STATE_AUTH_REQUIRED", "message": {"messageId": "m", "role": "ROLE_AGENT", "content": [
        {"data": {"data": part}, "metadata": {"adk_type": "function_call", "adk_is_long_running": True}}]}}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            seen.append((self.path, self.headers.get("authorization"), self.headers.get("x-serverless-authorization")))
            out = json.dumps({"task": task}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/a2a", seen
    srv.shutdown()


def run(url, state):
    async def go():
        runner = InMemoryRunner(agent=build_agent(url, model=FakeLlm()), app_name="t")
        s = await runner.session_service.create_session(app_name="t", user_id="u")
        msg = types.Content(role="user", parts=[types.Part(text="読んで")])
        return [e async for e in runner.run_async(user_id="u", session_id=s.id, new_message=msg, state_delta=state)]
    return asyncio.run(go())


def test_token_and_consent_pass_through(child, monkeypatch):
    monkeypatch.setenv("GE_AUTH_ID", "auth")
    url, seen = child
    events = run(url, {"temp:auth": "USER_TOKEN"})
    for e in events:
        print(e.author, e.error_message, e.long_running_tool_ids, [p.function_call.name if p.function_call else p.text for p in (e.content.parts if e.content else [])])
    assert seen and seen[0][1] == "Bearer USER_TOKEN"
    calls = [c for e in events for c in e.get_function_calls() if c.name == "adk_request_credential"]
    assert calls and calls[0].args["authConfig"]["exchangedAuthCredential"]["oauth2"]["authUri"] == "https://accounts.google.com/o/x"


def test_no_token_means_no_call(child, monkeypatch):
    monkeypatch.setenv("GE_AUTH_ID", "auth")
    url, seen = child
    try:
        run(url, {})
    except PermissionError:
        pass
    assert not seen


def test_invoker_token_is_separate_from_user_token(child, monkeypatch):
    monkeypatch.setenv("GE_AUTH_ID", "auth")
    monkeypatch.setattr(parent, "invoker_token", lambda url: "AGENT_TOKEN")
    url, seen = child
    run(url, {"temp:auth": "USER_TOKEN"})
    assert seen[0][1:] == ("Bearer USER_TOKEN", "Bearer AGENT_TOKEN")


@pytest.mark.parametrize("url,audience", [
    ("https://x-uc.a.run.app/a2a", "https://x-uc.a.run.app"),
    ("http://x.run.app/a2a", None), ("https://x.run.app.example.com/a2a", None),
    ("https://us-central1-aiplatform.googleapis.com/a2a", None), ("", None)])
def test_invoker_token_only_for_cloud_run(monkeypatch, url, audience):
    asked = []
    monkeypatch.setattr(parent.id_token, "fetch_id_token", lambda req, aud, **k: asked.append(aud) or "t")
    parent.invoker_token(url)
    assert asked == ([audience] if audience else [])
