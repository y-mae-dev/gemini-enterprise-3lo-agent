"""質問した本人のトークンを付けて、A2A エージェントを呼ぶ親エージェント。"""

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from a2a.client.client import ClientCallContext
from google.adk.a2a import _compat
from google.adk.a2a.agent.config import A2aRemoteAgentConfig, ParametersConfig, RequestInterceptor
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.apps import App
from google.adk.models import Gemini
from google.auth.transport.requests import Request
from google.oauth2 import id_token


def user_token(state) -> str | None:
    """GE が渡した本人のアクセストークンを取り出す。"""
    return state.get(f"temp:{os.environ['GE_AUTH_ID']}")


def invoker_token(url: str) -> str | None:
    """Cloud Run の IAM 認証に使う、このエージェント自身の ID トークンを取得する。"""
    u = urlsplit(url)
    if u.scheme != "https" or not (u.hostname or "").endswith(".run.app"):
        return None
    return id_token.fetch_id_token(Request(), f"https://{u.hostname}", bind_id_token=False)


async def attach_user_token(ctx, message, params: ParametersConfig):
    token = user_token(ctx.session.state)
    if not token:
        # トークンなしで呼ぶと、A2A エージェントが本人を確認できないので止める
        raise PermissionError("本人のトークンがありません")
    headers = {"Authorization": f"Bearer {token}"}
    # IAM 認証のトークンは別のヘッダーに入れ、本人のトークンを上書きしない
    if invoker := await asyncio.to_thread(invoker_token, os.environ.get("A2A_URL", "")):
        headers["X-Serverless-Authorization"] = f"Bearer {invoker}"
    params.client_call_context = ClientCallContext(service_parameters=headers)
    return message, params


def load_card(url: str):
    data = json.loads((Path(__file__).parent / "card.json").read_text())
    data["url"] = url
    return _compat.parse_agent_card(data)


def build_agent(url: str, model=None, **remote_args) -> Agent:
    child = RemoteA2aAgent(
        name="bigquery_reader",
        description="質問した人の権限で BigQuery を読み、誰として動いているかを答える",
        agent_card=load_card(url),
        config=A2aRemoteAgentConfig(request_interceptors=[RequestInterceptor(before_request=attach_user_token)]),
        use_legacy=False,
        **remote_args,
    )
    return Agent(
        name="ge_3lo_parent",
        model=model or Gemini(model=os.environ.get("MODEL", "gemini-3.8-flash"), client_kwargs={"location": "global"}),
        instruction="BigQuery や「誰として動いている？」の質問は bigquery_reader に渡す。結果は書き換えない。",
        sub_agents=[child],
    )


if os.environ.get("A2A_URL"):
    root_agent = build_agent(os.environ["A2A_URL"])
    app = App(name="app", root_agent=root_agent)
