import pytest
from google.api_core.exceptions import PermissionDenied
from google.cloud.agentidentitycredentials_v1 import RetrieveCredentialsResponse

from scripts.check_token_access import check


class Client:
    def __init__(self, result):
        self.result = result

    def retrieve_credentials(self, req):
        if isinstance(self.result, Exception):
            raise self.result
        return RetrieveCredentialsResponse(self.result)


@pytest.mark.parametrize("result,expected", [
    ({"success": {"header": "Authorization: Bearer", "token": "secret"}}, "取得できた"),
    ({"uri_consent_required": {"authorization_uri": "https://x.test"}}, "同意がまだ無い"),
    (PermissionDenied("no"), "HTTP 403"),
])
def test_reports_result_without_token(result, expected):
    out = check(Client(result), "p", "u", ["s"])
    assert expected in out and "secret" not in out
