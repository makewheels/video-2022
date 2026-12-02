import json
from dataclasses import replace
from unittest.mock import patch

import pytest
from test_developer_apps import FIXTURES, LEGACY, NOW, Database, call

from video_serverless.adapters.developer_webhooks import post_webhook
from video_serverless.developer_application import build_developer_application

PING = json.loads((FIXTURES / "legacy-app.json").read_text())[5]
APP_ID = PING["success"]["request"]["path"]["appId"]


def application(post):
    db = Database()
    db["user"].docs.append({"_id": "owner", "token": "fixture-user-token"})
    app = build_developer_application(enabled=True, apps_enabled=True, database_provider=lambda: db,
                                      jwt_secret="fixture", webhook_post=post)
    routes = app.app_routes
    app.app_routes = replace(routes, apps=replace(routes.apps, uuid=lambda: APP_ID, secret=lambda: "测试-key"),
                             webhooks=replace(routes.webhooks, clock=lambda: NOW) if routes.webhooks else None)
    created = json.loads(call(app, LEGACY[0]).body)["data"]
    assert created["status"] == "active" and created["webhookEvents"] == []
    return app


@pytest.mark.parametrize("status", [204, 302, 503, TimeoutError()])
def test_registered_ping(status):
    app = application(post_webhook)
    settings = {"webhookUrl": "https://example.invalid/path?q=1", "webhookEvents": ["test.ping"]}
    assert json.loads(call(app, LEGACY[2], json=settings).body)["code"] == 0
    with patch("video_serverless.adapters.developer_webhooks.HTTPSConnection") as factory:
        conn = factory.return_value
        if isinstance(status, Exception):
            conn.getresponse.side_effect = status
        else:
            conn.getresponse.return_value.status = status
        response = call(app, PING)
        assert response.status == 200 and json.loads(response.body) == PING["success"]["response"]["body"]
        factory.assert_called_once_with("example.invalid", None, timeout=10)
        # Captured independently with Fastjson 1.2.83 and javax.crypto.Mac.
        conn.request.assert_called_once_with(
            "POST", "/path?q=1",
            body=(b'{"data":{"message":"This is a test webhook event"},"appId":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",'
                  b'"event":"test.ping","timestamp":1704164645000}'),
            headers={"Content-Type": "application/json", "X-Webhook-Event": "test.ping",
                     "X-Webhook-Signature": "sha256=94a386a69d25c782a40ae80955c927d41cd8aee5e17b382945808613ad650d90"})
        conn.close.assert_called_once()


def test_filters_and_errors():
    app = application(lambda *args: pytest.fail("unexpected delivery"))
    for url, events in [("", ["test.ping"]), ("https://example.invalid", ["video.ready"])]:
        call(app, LEGACY[2], json={"webhookUrl": url, "webhookEvents": events})
        assert json.loads(call(app, PING).body) == PING["success"]["response"]["body"]
    assert json.loads(call(app, PING, "failure").body) == PING["failure"]["response"]["body"]
    assert json.loads(call(app, PING, headers={}).body) == {
        "code": 1, "message": "App does not belong to this user", "data": None}
    assert call(application(None), PING).status == 404
