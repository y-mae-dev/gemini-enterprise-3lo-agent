"""自分の権限で、指定したユーザー ID の同意済みトークンを取得できるかを調べる。

自分の検証用アカウントの ID だけに使う。トークンの値は表示しない。
使い方: uv run python scripts/check_token_access.py <auth provider の完全な名前> <ユーザー ID> <スコープ>...
"""

import sys

from google.api_core.exceptions import GoogleAPICallError
from google.cloud.agentidentitycredentials_v1 import (
    AuthProviderCredentialsServiceClient,
    RetrieveCredentialsRequest,
)

# default_continue_uri の無い auth provider では必須。この確認では開かない
CONTINUE_URI = "http://localhost:8501/commit"


def check(client, provider: str, user_id: str, scopes: list[str]) -> str:
    try:
        r = client.retrieve_credentials(RetrieveCredentialsRequest(
            auth_provider=provider, user_id=user_id, scopes=scopes, continue_uri=CONTINUE_URI))
    except GoogleAPICallError as e:
        return f"取得できない: HTTP {int(e.code)} {e.message}"
    if "success" in r:
        return "取得できた（値は表示しない）"
    if "uri_consent_required" in r:
        return "呼び出しは通ったが、この ID の同意がまだ無い"
    return "取得できない: 同意が拒否されたか、処理中"


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    print(check(AuthProviderCredentialsServiceClient(transport="rest"), sys.argv[1], sys.argv[2], sys.argv[3:]))
