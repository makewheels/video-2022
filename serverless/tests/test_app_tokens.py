import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from video_serverless.adapters.app_tokens import AppTokens
from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.business.app_tokens import ApplicationTokens
from video_serverless.developer_application import DeveloperApplication
from video_serverless.http import Request

FIXTURES = Path(__file__).resolve().parents[1] / "contracts/developer-auth"
CREATE, VERIFY = [r for r in json.loads((FIXTURES / "legacy-app.json").read_text())
                  if r["path"].startswith("/developer/token/")]
APP = dict(CREATE["success"]["request"]["json"], userId="user-example", status="active")
SECRET = "m046-fixture-only"
NOW = 1704164645
CLAIMS = dict(appId=APP["appId"], userId=APP["userId"], iat=NOW, exp=NOW + 86400)


def signed(secret, alg, claims):
    def encode(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")
    content = b".".join(encode(json.dumps(value, separators=(",", ":")).encode()) for value in ({"alg": alg}, claims))
    signature = hmac.digest(secret.encode().ljust(32, b"\0"), content, getattr(hashlib, "sha" + alg[2:]))
    return (content + b"." + encode(signature)).decode()


def application(app=APP):
    store = Mock()
    store.by_app_id.side_effect = lambda key: app if key == app["appId"] else None
    return DeveloperApplication(None, app_tokens=ApplicationTokens(
        store, AppTokens(SECRET), lambda: datetime.fromtimestamp(NOW, UTC)))


@pytest.mark.parametrize("row", [CREATE, VERIFY], ids=["create", "verify"])
@pytest.mark.parametrize("case", ["success", "failure"])
def test_java_fixture(row, case):
    sample = row[case]
    response = application().dispatch(Request("POST", row["path"], body=json.dumps(sample["request"]["json"]).encode()))
    assert response.status == sample["response"]["status"]
    assert json.loads(response.body) == sample["response"]["body"]


@pytest.mark.parametrize("token", [
    signed(SECRET, "HS256", dict(CLAIMS, exp=NOW)),
    signed(SECRET, "HS256", dict(CLAIMS, nbf=NOW + 1)),
    signed("wrong", "HS256", CLAIMS),
    signed(SECRET, "HS384", CLAIMS),
    *(signed(SECRET, "HS256", {k: v for k, v in CLAIMS.items() if k != missing}) for missing in CLAIMS),
])
def test_invalid_response(token):
    response = application().dispatch(Request("POST", VERIFY["path"], body=json.dumps({"token": token}).encode()))
    assert response.status == 200
    assert json.loads(response.body) == VERIFY["failure"]["response"]["body"]


@pytest.mark.parametrize(("size", "alg"), [(15, "HS256"), (16, "HS256"), (24, "HS384"), (32, "HS512")])
def test_utf8_key_selection(size, alg):
    secret = "é" * size
    codec = AppTokens(secret)
    token = codec.issue(APP["appId"], APP["userId"], NOW)
    assert token == signed(secret, alg, CLAIMS)
    assert codec.verify(signed(secret, alg, dict(CLAIMS, nbf=NOW)), NOW)["valid"]


def test_account_and_app_tokens_with_same_key():
    account = AccountTokens(SECRET.encode())
    app = AppTokens(SECRET)
    token = account.issue(Mock(id="developer", email="example@example.invalid"), NOW)
    assert app.verify(token, NOW) is None
    assert account.identity("Bearer " + app.issue("app", "user", NOW), NOW) is None


@pytest.mark.parametrize("changes", [{"status": "disabled"}, {"appSecret": "rotated"}])
def test_create_checks_stored_credentials(changes):
    response = application(dict(APP, **changes)).dispatch(Request(
        "POST", CREATE["path"], body=json.dumps(CREATE["success"]["request"]["json"]).encode()))
    assert json.loads(response.body) == CREATE["failure"]["response"]["body"]


def test_routes_default_off():
    assert DeveloperApplication(None).dispatch(Request("POST", VERIFY["path"])).status == 404
