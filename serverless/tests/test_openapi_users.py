import json
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from starlette.testclient import TestClient
from test_developer_apps import FIXTURES, NOW, Database

from video_serverless.adapters.app_tokens import AppTokens
from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application

ME, PUBLIC = json.loads((FIXTURES / "openapi-v1.json").read_text())[:2]
USER = ME["success"]["precondition"]["userId"]
APP_A, APP_B = ObjectId(), ObjectId()
USER_ACCESS = ME["success"]["precondition"]["accessToken"]
APP_ACCESS = PUBLIC["success"]["request"]["headers"]["Authorization"].removeprefix("Bearer ")
PUBLIC_PATH = PUBLIC["path"].format(userId=USER)


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture
def setup():
    db = Database()
    app = build_backend_application(lambda: db, None, profile="prod", local_clock=lambda: NOW,
                                    display_timezone=UTC, worker=1, datacenter=1)
    assert not db  # Startup does not create OAuth indexes or open a collection.
    app.openapi_users.oauth.clock = lambda: NOW
    db["oAuthApp"].docs.extend([
        {"_id": APP_A, "status": "active", "clientId": "client-a"},
        {"_id": APP_B, "status": "active", "clientId": "client-b"},
    ])
    db["user"].docs.append({"_id": USER, "phone": "00000000000", "token": "ordinary-user-token",
                            "createTime": NOW, "updateTime": NOW, "subscriberCount": None, "videoCount": None})
    db["oAuthToken"].docs.extend([
        dict(accessToken=USER_ACCESS, refreshToken="refresh-only", appId=str(APP_A), userId=USER,
             scopes=[], expiresAt=NOW),
        dict(accessToken=APP_ACCESS, appId=str(APP_B), userId=None, scopes=[], expiresAt=NOW),
    ])
    with TestClient(create_user_asgi(app)) as client:
        yield client, db


@pytest.mark.parametrize("route,outcome", [
    (ME, "success"), (ME, "failure"), (ME, "appOnlyFailure"),
    (PUBLIC, "success"), (PUBLIC, "failure"), (PUBLIC, "unknownAccess"), (PUBLIC, "inactiveApp"),
])
def test_java_contract(setup, route, outcome):
    client, db = setup
    if outcome == "unknownAccess":
        db["oAuthToken"].docs[1]["expiresAt"] = NOW - timedelta(milliseconds=1)
    if outcome == "inactiveApp":
        db["oAuthApp"].docs[1]["status"] = "suspended"
    sample = route[outcome]
    request = sample["request"]
    path = route["path"].format(**request.get("path", {}))
    headers = request.get("headers", {})
    if outcome == "appOnlyFailure":
        headers = {**headers, "token": "ordinary-user-token"}
    # Neither route binds query parameters, including pagination or a replacement user ID.
    response = client.get(path, headers=headers, params={"userId": "other", "page": "bad"})
    assert response.status_code == sample["response"]["status"]
    assert response.json() == sample["response"]["body"]


@pytest.mark.parametrize("route", [ME["path"], PUBLIC_PATH])
def test_other_token_types_are_not_oauth_access_tokens(setup, route):
    client, _ = setup
    now = int(NOW.timestamp())
    account = SimpleNamespace(id="developer-a", email="developer@example.org")
    account_jwt = AccountTokens(b"fixture-only").issue(account, now)
    app_jwt = AppTokens("fixture-only").issue(str(APP_A), USER, now)
    for wrong_token in (account_jwt, app_jwt, "refresh-only", "ordinary-user-token"):
        response = client.get(route, headers=bearer(wrong_token))
        assert response.status_code == 401
        assert response.json() == {"code": 401, "message": "Invalid or expired access token"}
    response = client.get(route, headers={"token": "ordinary-user-token", "Authorization": "bearer " + USER_ACCESS})
    assert response.status_code == 401
    assert response.json() == {"code": 401, "message": "Missing or invalid Authorization header"}


def test_access_is_scoped_to_token_app_but_public_lookup_is_global(setup):
    client, db = setup
    db["oAuthToken"].docs[1].update(userId="another-user", scopes=["unrelated:read"])
    db["user"].docs.append(dict(_id="another-user", phone="123456", createTime=NOW, updateTime=NOW))
    headers = {**bearer(APP_ACCESS), "X-App-Id": str(APP_A), "token": "ordinary-user-token"}
    assert client.get(ME["path"], headers=headers).json()["data"]["id"] == "another-user"
    assert client.get(PUBLIC_PATH, headers=headers).json() == PUBLIC["success"]["response"]["body"]
    db["oAuthApp"].docs.pop(1)
    for route in (ME["path"], PUBLIC_PATH):
        response = client.get(route, headers=headers)
        assert response.status_code == 403
        assert response.json() == {"code": 403, "message": "OAuth application is not active"}
    assert client.get(ME["path"], headers=bearer(USER_ACCESS)).json()["data"]["id"] == USER


@pytest.mark.parametrize("phone,masked", [(None, None), ("123456", "123456"), ("1234567", "123****4567"),
                                         ("12😀345", "12\ud83d****\ude00345")])
def test_current_user_masks_a_snapshot(setup, phone, masked):
    client, db = setup
    user = db["user"].docs[0]
    user["phone"] = phone
    response = client.get(ME["path"], headers=bearer(USER_ACCESS))
    assert response.status_code == 200
    assert response.json()["data"] == {
        **ME["success"]["response"]["body"]["data"], "phone": masked,
    }
    assert user["phone"] == phone and user["token"] == "ordinary-user-token"


def test_path_binding_missing_user_and_unmapped_collection(setup):
    client, db = setup
    user_id = ObjectId()
    db["user"].docs[0]["_id"] = user_id
    assert client.get(f"/api/v1/users/{user_id}", headers=bearer(APP_ACCESS)).json()["data"]["id"] == str(user_id)
    for path in (ME["path"], PUBLIC_PATH):
        response = client.get(path, headers=bearer(USER_ACCESS))
        assert response.status_code == 200
        assert response.json() == {"code": 14, "message": "用户不存在", "data": None}
    for method in ("GET", "POST"):
        assert client.request(method, "/api/v1/users", headers=bearer(USER_ACCESS)).status_code == 404
    assert client.post(PUBLIC_PATH, headers=bearer(USER_ACCESS)).json()["code"] == 1
    assert len(db["user"].docs) == 1
