"""環境変数から設定を読む。"""

import os
import re
from dataclasses import dataclass

KNOWN_TARGETS = ("bigquery", "github", "jira")


@dataclass(frozen=True)
class Settings:
    project: str
    location: str
    targets: tuple[str, ...]
    continue_uri: str
    github_scope: str
    jira_project: str
    model: str

    def auth_provider(self, target: str) -> str:
        return f"projects/{self.project}/locations/{self.location}/authProviders/{target}-3lo"


def load_settings(env=os.environ) -> Settings:
    targets = tuple(t.strip() for t in env.get("TARGETS", "bigquery").split(",") if t.strip())
    unknown = set(targets) - set(KNOWN_TARGETS)
    if unknown or not targets:
        raise ValueError(f"TARGETS は {', '.join(KNOWN_TARGETS)} から選ぶ: {env.get('TARGETS')!r}")
    project = env.get("LAB_PROJECT", "")
    if not project:
        raise ValueError("LAB_PROJECT が空です。app/.env を確認してください")
    location = env.get("LAB_LOCATION") or "us-central1"
    if location == "global":
        raise ValueError("auth provider は global に置けません。LAB_LOCATION にリージョンを入れてください")
    jira_project = env.get("JIRA_PROJECT") or "SCRUM"
    if not re.fullmatch(r"[A-Z][A-Z0-9_]+", jira_project):
        raise ValueError("JIRA_PROJECT はプロジェクトキー（例: SCRUM）で指定してください")
    return Settings(
        project=project,
        location=location,
        targets=targets,
        continue_uri=env.get("CONTINUE_URI") or "http://localhost:8501/commit",
        github_scope=env.get("GITHUB_SCOPE") or "read:user",
        jira_project=jira_project,
        model=env.get("MODEL") or "gemini-3.8-flash",
    )
