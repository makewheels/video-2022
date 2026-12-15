from dataclasses import replace
from datetime import UTC
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient
from test_openapi_users import APP_A, APP_ACCESS, CONTRACT, NOW, OpenAPIDatabase, Signer, bearer

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.notifications import NotificationStore

ROUTE = next(row for row in CONTRACT if row["source"] == "ApiNotificationController.getNotifications")
PATH = ROUTE["path"]
USER = ROUTE["success"]["precondition"]["userId"]
USER_ACCESS = ROUTE["success"]["precondition"]["accessToken"]


@pytest.fixture
def build():
    db = OpenAPIDatabase()
    db["oAuthApp"].docs.append({"_id": APP_A, "status": "active"})
    db["user"].docs.append({"_id": USER, "token": "ordinary-user-token", "createTime": NOW})
    for token, owner in ((USER_ACCESS, USER), (APP_ACCESS, None), ("missing-user", "missing")):
        db["oAuthToken"].docs.append(dict(accessToken=token, appId=str(APP_A), userId=owner, expiresAt=NOW))

    def factory(**flags):
        app = build_backend_application(lambda: db, Signer(), profile="prod", local_clock=lambda: NOW,
                                        display_timezone=UTC, worker=1, datacenter=1, **flags)
        app.openapi_users.oauth.clock = lambda: NOW
        return app

    return factory


@pytest.fixture
def setup(build):
    app = build(notification_reads=True)
    store = Mock(spec=NotificationStore)
    store.page.return_value = ()
    store.count.return_value = 0
    reader = replace(app.notifications.notifications, store=store)
    app = replace(app, notifications=replace(app.notifications, notifications=reader),
                  openapi_users=replace(app.openapi_users, notifications=reader))
    with TestClient(create_user_asgi(app)) as client:
        yield client, store


@pytest.mark.parametrize("writes", [False, True])
def test_v1_requires_notification_reads(build, writes):
    app = build(notification_writes=writes)
    with TestClient(create_user_asgi(app)) as client:
        assert client.get(PATH, headers=bearer(USER_ACCESS)).status_code == 404


def test_enabled_route_reuses_existing_notifications(build):
    app = build(notification_reads=True)
    with TestClient(create_user_asgi(app)) as client:
        assert client.get(PATH).status_code == 401
    assert app.openapi_users.notifications is app.notifications.notifications


@pytest.mark.parametrize("outcome", ["success", "failure", "appOnlyFailure"])
def test_v1_matches_java_notification_contract(setup, outcome):
    client, store = setup
    sample = ROUTE[outcome]
    response = client.get(PATH, headers=sample["request"].get("headers"))
    assert (response.status_code, response.json()) == (sample["response"]["status"], sample["response"]["body"])
    assert store.mock_calls == ([call.page(USER, 0, 20), call.count(USER)]
                                if outcome == "success" else [])


def test_v1_caps_size_before_offset_and_serializes_the_legacy_page(setup):
    client, store = setup
    row = {"id": "notice", "toUserId": USER, "fromUserId": "sender", "type": "COMMENT", "content": "评论",
           "relatedVideoId": "video", "relatedCommentId": None, "read": False, "createTime": NOW}
    store.page.return_value = (row,)
    store.count.return_value = 101
    response = client.get(PATH, params={"page": 2, "size": 99, "pageSize": 1}, headers=bearer(USER_ACCESS))
    assert (response.status_code, response.headers["Content-Type"]) == (200, "application/json")
    assert response.json() == {"code": 0, "message": "success", "data": {
        "list": [{**row, "createTime": "2024-01-02T03:04:05.000Z"}], "total": 101,
        "totalPages": 3, "currentPage": 2, "pageSize": 50}}
    assert store.mock_calls == [call.page(USER, 100, 50), call.count(USER)]


@pytest.mark.parametrize("params", [{"page": "two"}, {"size": "2147483648"}])
def test_v1_rejects_invalid_int_parameters_before_notification_reads(setup, params):
    client, store = setup
    response = client.get(PATH, params=params, headers=bearer(USER_ACCESS))
    assert (response.status_code, response.json()) == (200, {"code": 1, "message": "未知错误", "data": None})
    assert store.mock_calls == []


def test_v1_rejects_legacy_token_and_requires_an_existing_oauth_user(setup):
    client, store = setup
    assert client.get(PATH, headers={"token": "ordinary-user-token"}).status_code == 401
    response = client.get(PATH, headers=bearer("missing-user"))
    assert (response.status_code, response.json()) == (200, {"code": 14, "message": "用户不存在", "data": None})
    assert store.mock_calls == []


def test_v1_read_methods_keep_existing_oauth_http_behavior(setup):
    client, store = setup
    headers = bearer(USER_ACCESS)
    assert client.options(PATH).status_code == 401
    options = client.options(PATH, headers=headers)
    assert (options.status_code, options.headers["Allow"]) == (200, "GET,HEAD,OPTIONS")
    assert client.post(PATH, headers=headers).json() == {"code": 1, "message": "未知错误", "data": None}
    assert client.get(PATH + "/getUnreadCount", headers=headers).status_code == 404
    assert store.mock_calls == []
    head = client.head(PATH, headers=headers)
    assert (head.status_code, head.content) == (200, b"")
    assert store.mock_calls == [call.page(USER, 0, 20), call.count(USER)]
