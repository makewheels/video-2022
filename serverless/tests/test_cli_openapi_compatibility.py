import base64
import json
from contextlib import ExitStack
from datetime import UTC, timedelta
from types import SimpleNamespace
from urllib.parse import urlencode

import bcrypt
import pytest
from bson import ObjectId
from starlette.testclient import TestClient
from test_developer_apps import NOW
from test_openapi_users import OpenAPIDatabase
from test_public_video_application import Signer

from video_serverless import backend_bootstrap, backend_fc
from video_serverless.adapters.user_asgi import create_user_asgi

CLI = "/user/getUserByToken"
ME = "/api/v1/users/me"
TOKEN = "/oauth/token"
REVOKE = "/oauth/revoke"
CLI_TOKEN = "1234567890123456789"
USER_ID = "fixture-user"
PHONE = "00000000000"
CLIENT_FORM = {"grant_type": "client_credentials", "client_id": "fixture-app", "client_secret": "fixture-only"}


@pytest.fixture(params=["asgi", "fc"])
def compose(request, monkeypatch):
    with ExitStack() as stack:
        yield lambda **options: build_composed(request.param, monkeypatch, stack, **options)


def build_composed(adapter, monkeypatch, stack, **options):
    db = OpenAPIDatabase()
    monkeypatch.setattr(backend_bootstrap, "datetime", SimpleNamespace(now=lambda tz: NOW.astimezone(tz)))
    app = backend_bootstrap.build_backend_application(
        database_provider=lambda: db, urls=Signer(), profile="prod", local_clock=lambda: NOW,
        display_timezone=UTC, worker=1, datacenter=1, **options,
    )
    assert not db
    base_url = "https://backend.invalid"
    client = None
    if adapter == "asgi":
        client = stack.enter_context(TestClient(create_user_asgi(app), base_url=base_url))
    else:
        runtime = SimpleNamespace(application=app, base_url=base_url)
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
        monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)

    def send(path, *, method="GET", query=(), form=None, headers=None):
        headers = dict(headers or {})
        body = ""
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form)
        if client is not None:
            response = client.request(method, path, params=query, content=body, headers=headers)
            return response.status_code, response.json()
        response = backend_fc.handler({
            "httpMethod": method, "path": path, "rawQueryString": urlencode(query),
            "headers": headers, "body": body,
        }, None)
        return response["statusCode"], json.loads(response["body"])

    return db, send


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def current_cli(send, token):
    return send(CLI, query={"token": token}, headers={"token": token})


def test_exchange_routes_are_disabled_by_default(compose):
    db, send = compose()
    for path in (TOKEN, REVOKE):
        assert send(path, method="POST", form=CLIENT_FORM)[0] == 404
    assert not db


def test_oauth_and_cli_credentials_share_user_records_without_cross_authentication(compose):
    db, send = compose(oauth_exchange=True)
    app_id = ObjectId()
    db.oAuthApp.docs.append({
        "_id": app_id, "clientId": CLIENT_FORM["client_id"], "status": "active", "scopes": [],
        "clientSecretHash": bcrypt.hashpw(CLIENT_FORM["client_secret"].encode(), bcrypt.gensalt(4)).decode(),
    })
    db.user.docs.append({"_id": USER_ID, "phone": PHONE, "token": CLI_TOKEN, "createTime": NOW, "updateTime": NOW})
    db.oAuthToken.docs.append({
        "appId": str(app_id), "userId": USER_ID, "accessToken": "legacy-access",
        "refreshToken": "legacy-refresh", "scopes": [], "expiresAt": NOW + timedelta(hours=1),
    })

    status, cli = current_cli(send, CLI_TOKEN)
    assert (status, cli["code"], cli["data"]["token"], cli["data"]["phone"]) == (200, 0, CLI_TOKEN, PHONE)
    assert send(ME, headers=bearer(CLI_TOKEN)) == (
        401, {"code": 401, "message": "Invalid or expired access token"},
    )

    assert send(TOKEN, method="POST", query={"grant_type": "client_credentials"},
                form={"grant_type": "unsupported"}) == (
        200, {"code": 1, "message": "Unsupported grant_type: client_credentials,unsupported", "data": None},
    )
    basic = base64.b64encode(f"{CLIENT_FORM['client_id']}:{CLIENT_FORM['client_secret']}".encode()).decode()
    status, issued = send(
        TOKEN, method="POST", query={"grant_type": "client_credentials"},
        form={"client_id": "ignored", "client_secret": "ignored"},
        headers={"Authorization": f"Basic {basic}", "token": CLI_TOKEN},
    )
    assert (status, issued["code"]) == (200, 0)
    pair = issued["data"]
    assert (pair["tokenType"], pair["expiresIn"], pair["scope"]) == ("Bearer", 7200, "")
    assert send(f"/api/v1/users/{USER_ID}", headers=bearer(pair["accessToken"]))[1]["data"]["id"] == USER_ID
    assert send(ME, headers=bearer(pair["accessToken"]) | {"token": CLI_TOKEN}) == (
        200, {"code": 15, "message": "用户未登录", "data": None},
    )
    assert current_cli(send, pair["accessToken"])[1]["code"] == 13
    assert send("/user/getMyProfile", headers={"token": pair["accessToken"]}) == (
        401, {"code": 401, "message": "请先登录"},
    )
    assert send(TOKEN, method="POST", form=CLIENT_FORM | {"client_secret": CLI_TOKEN}) == (
        200, {"code": 1, "message": "Invalid client credentials", "data": None},
    )

    status, refreshed = send(
        TOKEN, method="POST", form={"grant_type": "refresh_token", "refresh_token": "legacy-refresh"},
    )
    assert (status, refreshed["code"]) == (200, 0)
    linked = refreshed["data"]["accessToken"]
    status, profile = send(ME, headers=bearer(linked))
    assert (status, profile["code"], profile["data"]["id"]) == (200, 0, cli["data"]["id"])
    assert profile["data"]["token"] is None and profile["data"]["phone"] == "000****0000"
    assert send(ME, headers=bearer("legacy-access"))[0] == 401
    assert current_cli(send, linked)[1]["code"] == 13

    assert send(REVOKE, method="POST", form={"token": linked}) == (
        200, {"code": 0, "message": "success", "data": None},
    )
    assert send(ME, headers=bearer(linked))[0] == 401
    assert current_cli(send, CLI_TOKEN) == (200, cli)
    assert send(f"/api/v1/users/{USER_ID}", headers=bearer(pair["accessToken"]))[1]["code"] == 0
