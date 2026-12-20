"""CLI wire contract and OAuth access through the SCF entry point."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_developer_apps import Database
from test_openapi_webhooks import APP_A, APP_TOKEN, AUTH, NOW, build

from video_serverless import backend_scf

CLI = {"Content-Type": "application/json", "token": APP_TOKEN}


def request(headers):
    event = {"httpMethod": "GET", "path": "/api/v1/rateLimit/status",
             "headers": {"Host": "serverless.oneclick.video", **headers},
             "requestContext": {"sourceIp": "192.0.2.1"}}
    response = backend_scf.main_handler(event, None)
    assert response["isBase64Encoded"] is False
    return response


def get(headers):
    response = request(headers)
    return response["statusCode"], json.loads(response["body"])


@pytest.fixture
def db(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = Database()
    db["oAuthApp"].docs.append({"_id": APP_A, "status": "active", "clientId": "client"})
    db["oAuthToken"].docs.append({"accessToken": APP_TOKEN, "appId": str(APP_A), "expiresAt": NOW})
    app = build(db)
    app.openapi_users.oauth.clock = lambda: NOW
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: SimpleNamespace(application=app))
    return db


@pytest.mark.parametrize(("headers", "message"), [
    (CLI, "Missing or invalid Authorization header"),
    ({"X-API-Key": "client"}, "Missing or invalid Authorization header"),
    ({"Authorization": "Bearer invalid"}, "Invalid or expired access token"),
])
def test_invalid_identity(db, headers, message):
    assert get(headers) == (401, {"code": 401, "message": message})
    assert "rateLimitConfig" not in db


def test_inactive(db):
    db["oAuthApp"].docs[0]["status"] = "disabled"
    assert get(AUTH) == (403, {"code": 403, "message": "OAuth application is not active"})


def test_status(db):
    db["rateLimitConfig"].docs.append({"appId": "client", "minuteLimit": 10, "dayLimit": 100})
    status, result = get(AUTH | {"X-API-Key": "ignored"})
    assert status == 200
    assert result["code"] == 0 and result["message"] == "success"
    assert result["data"] == {"allowed": True, "minuteLimit": 10, "minuteRemaining": 10,
                              "dayLimit": 100, "dayRemaining": 100, "retryAfter": 0,
                              "resetTime": int(NOW.timestamp()) + 60}
    assert not db["rateLimitBucket"].docs


@pytest.mark.parametrize(("api_key", "key", "limits"), [
    ("alternate", "alternate", (60, 10000)),
    (" ", "192.0.2.1", (30, 5000)),
])
def test_status_refills_without_debit(db, api_key, key, limits):
    db["oAuthApp"].docs[0].pop("clientId")
    bucket = {"_id": key, "minuteLimit": 10, "dayLimit": 100,
              "minute": 60000, "day": 0, "at": NOW.replace(tzinfo=None) - timedelta(seconds=12)}
    db["rateLimitBucket"].docs.append(bucket.copy())
    for _ in range(2):
        status, result = get(AUTH | {"X-API-Key": api_key})
        assert status == 200
        data = result["data"]
        assert (data["minuteLimit"], data["dayLimit"]) == limits
        assert (data["minuteRemaining"], data["dayRemaining"]) == (3, 0)
        assert data["allowed"] is True and data["retryAfter"] == 0
    assert db["rateLimitBucket"].docs == [bucket]


def test_preview(monkeypatch):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    runtime = Mock(side_effect=AssertionError("unexpected runtime initialization"))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    response = request(AUTH)
    assert response["statusCode"] == 403 and response["body"] == "Read-only preview"
    runtime.assert_not_called()
