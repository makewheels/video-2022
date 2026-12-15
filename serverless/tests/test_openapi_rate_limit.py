from datetime import UTC
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient
from test_developer_apps import Database
from test_openapi_webhooks import APP_A, APP_TOKEN, NOW, build
from test_public_video_application import Signer

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.rate_limit import RateLimitDecision

USERS = "/api/v1/users/me"
WEBHOOKS = "/api/v1/webhooks"
HEADERS = {
    "x-ratelimit-limit": "4",
    "x-ratelimit-remaining": "3",
    "x-ratelimit-reset": "1700000060",
    "x-ratelimit-daily-limit": "2",
    "x-ratelimit-daily-remaining": "0",
}


def _rate_headers(response):
    return {key: value for key, value in response.headers.items() if key.startswith("x-ratelimit-")}


def test_v1_rate_limit_defaults_off():
    with TestClient(create_user_asgi(build(Database()))) as client:
        response = client.get(USERS)
    assert response.status_code == 401
    assert _rate_headers(response) == {}
    assert "retry-after" not in response.headers


def test_allowed_debits_once_and_preserves_downstream_status_and_auth():
    store = Mock()
    store.consume.return_value = RateLimitDecision(
        minute_limit=4, day_limit=2, minute_remaining=3, day_remaining=0, reset=1700000060, retry_after=0,
    )
    db = Database()
    app = build(db, rate_limits=store)
    app.openapi_users.oauth.clock = lambda: NOW
    db["oAuthApp"].docs.append({"_id": APP_A, "status": "active", "clientId": "fixture-client"})
    db["oAuthToken"].docs.append({"accessToken": APP_TOKEN, "appId": str(APP_A), "expiresAt": NOW})
    with TestClient(create_user_asgi(app)) as client:
        allowed = client.options(USERS, headers={"Authorization": f"Bearer {APP_TOKEN}"})
        unauthorized = client.get(USERS, headers={"X-API-Key": "fixture-key", "Authorization": "Bearer fixture"})
        missing = client.get("/api/v1/missing", headers={"Authorization": "Bearer fixture"})
        v1_root = client.get("/api/v1")
        outside = client.get("/api/v10/missing", headers={"Authorization": "Bearer fixture"})

    assert allowed.status_code == 200 and allowed.headers["allow"] == "GET,HEAD,OPTIONS"
    assert unauthorized.status_code == 401
    assert unauthorized.json() == {"code": 401, "message": "Invalid or expired access token"}
    assert [missing.status_code, v1_root.status_code, outside.status_code] == [404, 404, 404]
    for response in (allowed, unauthorized, missing, v1_root):
        assert _rate_headers(response) == HEADERS
        assert "retry-after" not in response.headers
    assert _rate_headers(outside) == {}
    assert store.consume.call_args_list == [
        call(APP_TOKEN, True), call("fixture-key", True), call("fixture", True), call("testclient", False),
    ]


@pytest.mark.parametrize(("method", "path"), [("GET", USERS), ("OPTIONS", WEBHOOKS), ("GET", "/api/v1/missing")])
def test_denied_stops_before_oauth_dispatch_and_journal(method, path):
    store = Mock()
    store.consume.return_value = RateLimitDecision(
        minute_limit=4, day_limit=2, minute_remaining=3, day_remaining=0, reset=1700000060, retry_after=43200,
    )
    database_provider = Mock(side_effect=AssertionError("rejected request must not reach route persistence"))
    app = build_backend_application(
        database_provider, Signer(), profile="prod", local_clock=lambda: NOW,
        display_timezone=UTC, worker=1, datacenter=1, openapi_webhooks=True, rate_limits=store,
    )
    with TestClient(create_user_asgi(app)) as client:
        response = client.request(method, path, headers={"Authorization": "Bearer fixture"})

    assert response.status_code == 429
    assert response.json() == {"error": "rate_limit_exceeded", "message": "请求频率超限", "retryAfter": 43200}
    assert response.headers["content-type"] == "application/json;charset=UTF-8"
    assert response.headers["retry-after"] == "43200"
    assert _rate_headers(response) == HEADERS
    assert "allow" not in response.headers
    store.consume.assert_called_once_with("fixture", True)
    database_provider.assert_not_called()
