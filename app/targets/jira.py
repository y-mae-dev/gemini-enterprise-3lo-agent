"""Jira を使う人本人の権限で読む。"""

from google.adk.auth.auth_credential import AuthCredential

from ..http import call, failure, user_token
from ..settings import Settings

# offline_access が無いと更新用のトークンが出ず、切れるたびに同意を求められる
SCOPES = ["read:jira-work", "read:jira-user", "offline_access"]
API = "https://api.atlassian.com"


async def _site(token: str) -> dict:
    """同意画面で選んだサイトのうち、Jira を読めるものを 1 つ返す。"""
    r = await call("GET", f"{API}/oauth/token/accessible-resources", token)
    if not r["ok"]:
        return r
    sites = [x for x in r["body"] if "read:jira-work" in x.get("scopes", [])]
    if not sites:
        return {"ok": False, "status": 200, "error": "Jira のサイトがありません。同意画面で選んだサイトを確認してください"}
    if len(sites) > 1:
        names = ", ".join(x["name"] for x in sites)
        return {"ok": False, "status": 200, "error": f"サイトが複数あります（{names}）。同意は 1 つに絞ってください"}
    return {"ok": True, "status": 200, "base": f"{API}/ex/jira/{sites[0]['id']}/rest/api/3"}


def build(s: Settings) -> tuple[list, list]:
    async def jira_whoami(credential: AuthCredential) -> dict:
        """Jira が、使う人本人の接続を誰と見ているかを返す。"""
        token = user_token(credential)
        site = await _site(token)
        if not site["ok"]:
            return failure(site)
        r = await call("GET", f"{site['base']}/myself", token)
        return {"ok": True, "running_as": r["body"]["displayName"]} if r["ok"] else failure(r)

    async def jira_list_issues(credential: AuthCredential) -> dict:
        """使う人本人に見える課題を、更新の新しい順に 20 件まで一覧する。"""
        token = user_token(credential)
        site = await _site(token)
        if not site["ok"]:
            return failure(site)
        r = await call("GET", f"{site['base']}/search/jql", token, params={
            "jql": f'project = "{s.jira_project}" ORDER BY updated DESC', "maxResults": 20, "fields": "summary,status"})
        if not r["ok"]:
            return failure(r)
        return {"ok": True, "issues": [
            {"key": x["key"], "summary": x["fields"]["summary"], "status": x["fields"]["status"]["name"]}
            for x in r["body"].get("issues", [])]}

    return [jira_whoami, jira_list_issues], []
