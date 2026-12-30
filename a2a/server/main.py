"""A2A エージェントを Cloud Run で動かすサーバー。

Cloud Run の IAM 認証には X-Serverless-Authorization を使い、
Authorization では質問した本人のトークンを受け取る。
"""

import os

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.routes.rest_routes import create_rest_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentInterface, AgentSkill
from a2a.utils.constants import PROTOCOL_VERSION_0_3, PROTOCOL_VERSION_1_0, TransportProtocol
from agentplatform.frameworks.a2a import create_agent_card
from google.adk.a2a.executor.a2a_agent_executor import A2aAgentExecutor
from google.adk.artifacts.in_memory_artifact_service import InMemoryArtifactService
from google.adk.memory.in_memory_memory_service import InMemoryMemoryService
from google.adk.runners import Runner
from google.adk.sessions.in_memory_session_service import InMemorySessionService
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.agent import root_agent

from .caller import ScopeCallContextBuilder, caller_email


class RequireVerifiedCaller:
    """本人を確かめられない呼び出しを、エージェントの処理に入る前に断る。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # カードだけは確認なしで返す。ほかの経路は、増えても既定で確認の対象になる
        if scope["type"] == "http" and scope["path"] != "/.well-known/agent-card.json":
            email = await run_in_threadpool(caller_email, Request(scope))
            if not email:
                await JSONResponse({"error": "caller could not be verified"}, 401,
                                   {"WWW-Authenticate": "Bearer"})(scope, receive, send)
                return
            scope["caller_email"] = email
        await self.app(scope, receive, send)


def build_runner() -> Runner:
    # 会話はメモリに置くので、インスタンスが入れ替わると消える
    return Runner(
        app_name=root_agent.name,
        agent=root_agent,
        artifact_service=InMemoryArtifactService(),
        session_service=InMemorySessionService(),
        memory_service=InMemoryMemoryService(),
    )


def build_app(url: str) -> Starlette:
    card = create_agent_card(
        agent_name="ge-3lo-a2a",
        description="使う人本人の同意と権限で BigQuery を読み、誰として動いているかと中身を答えるエージェント",
        skills=[AgentSkill(
            id="read_bigquery",
            name="BigQuery を読む",
            description="質問した人の権限で BigQuery のテーブルを読む",
            tags=["bigquery"],
        )],
    )
    del card.supported_interfaces[:]
    card.supported_interfaces.extend(
        AgentInterface(url=url, protocol_binding=b, protocol_version=v)
        for b in (TransportProtocol.HTTP_JSON, TransportProtocol.JSONRPC)
        for v in (PROTOCOL_VERSION_1_0, PROTOCOL_VERSION_0_3)
    )
    handler = DefaultRequestHandler(
        agent_executor=A2aAgentExecutor(runner=build_runner),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    return Starlette(middleware=[Middleware(RequireVerifiedCaller)], routes=[
        *create_agent_card_routes(agent_card=card),
        # Gemini Enterprise は、Cloud Run のエージェントを JSON-RPC で登録すると呼び出せる
        *create_jsonrpc_routes(
            request_handler=handler,
            rpc_url="/a2a",
            context_builder=ScopeCallContextBuilder(),
            enable_v0_3_compat=True,
        ),
        *create_rest_routes(
            request_handler=handler,
            context_builder=ScopeCallContextBuilder(),
            enable_v0_3_compat=True,
            path_prefix="/a2a",
        ),
    ])


app = build_app(os.environ.get("APP_URL", "http://localhost:8080") + "/a2a")
