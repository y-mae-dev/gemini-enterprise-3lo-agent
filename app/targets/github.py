"""GitHub を使う人本人の権限で読む。"""

from google.adk.auth.auth_credential import AuthCredential

from ..http import call, failure, user_token
from ..settings import Settings

API = "https://api.github.com"
HEADERS = {"X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ge-3lo-lab"}


def scopes(s: Settings) -> list[str]:
    return s.github_scope.split()


def build(s: Settings) -> tuple[list, list]:
    async def github_whoami(credential: AuthCredential) -> dict:
        """GitHub が、使う人本人の接続を誰と見ているかを返す。"""
        r = await call("GET", f"{API}/user", user_token(credential), headers=HEADERS)
        return {"ok": True, "running_as": r["body"]["login"]} if r["ok"] else failure(r)

    async def github_list_repos(credential: AuthCredential) -> dict:
        """使う人本人に見えるリポジトリを、更新の新しい順に 20 件まで一覧する。"""
        r = await call("GET", f"{API}/user/repos", user_token(credential), headers=HEADERS,
                       params={"per_page": 20, "sort": "updated"})
        if not r["ok"]:
            return failure(r)
        return {"ok": True, "repos": [{"name": x["full_name"], "private": x["private"]} for x in r["body"]]}

    return [github_whoami, github_list_repos], []
