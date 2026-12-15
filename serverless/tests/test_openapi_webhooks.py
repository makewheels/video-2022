import hmac
import json
import re
from dataclasses import replace
from datetime import UTC, timedelta

import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError
from starlette.testclient import TestClient
from test_developer_apps import FIXTURES, NOW, Collection, Database
from test_public_video_application import Signer

from video_serverless.adapters.openapi_webhook_delivery import build_event_publisher
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.openapi_webhooks import WebhookRequestError

PATH = "/api/v1/webhooks"
APP_A, APP_B = ObjectId("abcdefabcdefabcdefabcdef"), ObjectId()
APP_TOKEN = "11111111111111111111111111111111"
AUTH = {"Authorization": f"Bearer {APP_TOKEN}"}
OTHER_AUTH = {"Authorization": "Bearer other-app"}
HOOK = "hook-example"
EXAMPLE_SECRET = "e" * 32
SUCCESS = {"code": 0, "message": "success", "data": None}
UNKNOWN_ERROR = {"code": 1, "message": "未知错误", "data": None}
CONTRACT = {
    item["method"]: item for item in json.loads((FIXTURES / "openapi-v1.json").read_text())
    if item["source"].startswith("ApiWebhookController.")
}


class WebhookCollection(Collection):
    def __init__(self):
        super().__init__()
        self.indexes = []
        self.writes = []

    def create_index(self, key, *, name):
        assert key == name
        self.indexes.append(key)

    def find(self, query, projection=None):
        query = query.copy()
        if "events" not in query:
            return super().find(query, projection)
        event = query.pop("events")
        return [row for row in super().find(query, projection) if event in (row.get("events") or [])]

    def insert_one(self, doc):
        result = super().insert_one(doc)
        self.writes.append(self.docs[-1].copy())
        return result

    def replace_one(self, query, doc, *, upsert):
        assert upsert
        record = self.find_one(query)
        assert record is not None
        record.clear()
        record.update(doc)
        self.writes.append(doc.copy())


def build(db, **options):
    return build_backend_application(lambda: db, Signer(), profile="prod", local_clock=lambda: NOW,
                                     display_timezone=UTC, worker=1, datacenter=1, **options)


@pytest.fixture
def setup():
    db = Database()
    app = build(db, openapi_webhooks=True)
    assert not db
    app.openapi_webhooks.oauth.clock = lambda: NOW
    routes = replace(app.openapi_webhooks, webhooks=replace(app.openapi_webhooks.webhooks, clock=lambda: NOW))
    db["oAuthApp"].docs.extend([{"_id": APP_A, "status": "active"}, {"_id": APP_B, "status": "active"}])
    db["oAuthToken"].docs.extend([
        dict(accessToken=APP_TOKEN, appId=str(APP_A).upper(), userId=None, expiresAt=NOW),
        dict(accessToken="other-app", appId=str(APP_B), userId=None, expiresAt=NOW),
        dict(accessToken="expired", appId=str(APP_A), userId=None, expiresAt=NOW - timedelta(milliseconds=1)),
        dict(accessToken="missing-app", appId="missing-app", userId=None, expiresAt=NOW),
    ])
    db["webhookConfig"] = WebhookCollection()
    with TestClient(create_user_asgi(replace(app, openapi_webhooks=routes))) as client:
        yield client, db


def test_routes_default_to_disabled():
    db = Database()
    app = build(db)
    assert app.openapi_webhooks is None
    with TestClient(create_user_asgi(app)) as client:
        response = client.get(PATH)
    assert response.status_code != 401
    assert "webhookConfig" not in db


def test_register_list_delete_matches_java_contract(setup):
    client, db = setup
    configs = db["webhookConfig"]
    configs.new_id = lambda: HOOK
    expected = CONTRACT["POST"]["success"]["response"]
    response = client.post(PATH, headers=AUTH, json=CONTRACT["POST"]["success"]["request"]["json"])
    actual = response.json()
    secret = actual["data"]["secret"]
    assert re.fullmatch(r"[a-f0-9]{32}", secret)
    data = expected["body"]["data"] | {"appId": str(APP_A), "secret": secret}
    assert response.status_code == expected["status"]
    assert actual == {"code": 0, "message": "success", "data": data}
    assert configs.docs == [{
        "_id": HOOK, **{key: data[key] for key in ("appId", "url", "events", "secret", "status")},
        "createTime": NOW, "updateTime": NOW,
    }]
    assert configs.indexes == ["appId"]

    listed = client.get(PATH, headers=AUTH)
    assert listed.status_code == 200 and listed.json() == SUCCESS | {"data": [data]}
    other = client.get(PATH, headers=OTHER_AUTH)
    assert other.status_code == 200 and other.json() == CONTRACT["GET"]["success"]["response"]["body"]
    missing = client.delete(f"{PATH}/missing", headers=AUTH)
    assert missing.status_code == 200 and missing.json() == SUCCESS
    assert len(configs.docs) == 1
    # Java's delete checks application context, then deletes by ID across applications.
    deleted = client.delete(f"{PATH}/{HOOK}", headers=OTHER_AUTH)
    assert deleted.status_code == 200 and deleted.json() == CONTRACT["DELETE"]["success"]["response"]["body"]
    assert configs.docs == []


def test_object_id_delete_preserves_delivery_history(setup):
    client, db = setup
    hook_id = ObjectId()
    configs = db["webhookConfig"]
    configs.docs.append({"_id": hook_id, "appId": str(APP_A)})
    history = db["webhookDelivery"]
    history.docs.append({"webhookConfigId": str(hook_id)})
    assert client.delete(f"{PATH}/{hook_id}", headers=AUTH).json() == SUCCESS
    assert configs.docs == []
    assert history.docs == [{"webhookConfigId": str(hook_id)}]


@pytest.mark.parametrize(("method", "path"), [("POST", PATH), ("GET", PATH), ("DELETE", f"{PATH}/{HOOK}")])
@pytest.mark.parametrize(("headers", "status", "message"), [
    ({}, 401, "Missing or invalid Authorization header"),
    ({"Authorization": "bearer wrong"}, 401, "Missing or invalid Authorization header"),
    ({"Authorization": "Bearer developer-jwt", "token": "user-token"}, 401, "Invalid or expired access token"),
    ({"Authorization": "Bearer expired"}, 401, "Invalid or expired access token"),
    ({"Authorization": "Bearer missing-app"}, 403, "OAuth application is not active"),
])
def test_webhook_requires_oauth_application(setup, method, path, headers, status, message):
    client, db = setup
    response = client.request(method, path, headers=headers)
    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/json;charset=UTF-8"
    assert response.json() == {"code": status, "message": message}
    if not headers:
        assert response.json() == CONTRACT[method]["failure"]["response"]["body"]
    assert db["webhookConfig"].docs == []
    assert db["webhookConfig"].indexes == []


@pytest.mark.parametrize(("body", "url", "events"), [
    ({}, None, None),
    ({"events": ["made.up", "", None]}, None, ["made.up", "", None]),
    ({"url": "not a URL"}, "not a URL", None),
    ({"url": "", "events": []}, "", []),
    ({"url": 123.40, "events": [17, True]}, "123.4", ["17", "true"]),
    ({"url": None, "events": None}, None, None),
])
def test_register_keeps_java_dto_defaults_and_values(setup, body, url, events):
    client, db = setup
    response = client.post(PATH, headers=AUTH, json=body)
    assert response.status_code == 200 and response.json()["code"] == 0
    config = response.json()["data"]
    assert config["url"] == url and config["events"] == events
    assert client.get(PATH, headers=AUTH).json()["data"] == [config]
    saved = db["webhookConfig"].docs[0]
    assert ("url" in saved) == (url is not None)
    assert ("events" in saved) == (events is not None)


@pytest.mark.parametrize("body", [
    b"", b"null", b"[]", b'{"events":"event"}', b'{"events":{}}', b'{"events":[{}]}', b'{"url":[]}',
])
def test_invalid_dto_binding_uses_java_error_result(setup, body):
    client, db = setup
    response = client.post(PATH, headers=AUTH | {"Content-Type": "application/json"}, content=body)
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": "未知错误", "data": None}
    assert not db["webhookConfig"].docs


@pytest.mark.parametrize(("path", "allow"), [
    (PATH, "GET,HEAD,POST,OPTIONS"),
    (f"{PATH}/{HOOK}", "DELETE,OPTIONS"),
])
def test_options_keeps_spring_headers_and_requires_oauth(setup, path, allow):
    client, db = setup
    response = client.options(path, headers=AUTH)
    assert (response.status_code, response.content) == (200, b"")
    assert response.headers["Allow"] == allow
    assert response.headers["Accept-Patch"] == ""

    denied = client.options(path)
    assert (denied.status_code, denied.json()) == (401, CONTRACT["GET"]["failure"]["response"]["body"])
    assert denied.headers["Allow"] == "GET, HEAD, POST, PUT, DELETE, OPTIONS, TRACE, PATCH"
    assert "Accept-Patch" not in denied.headers
    assert not db["webhookConfig"].indexes


@pytest.mark.parametrize(("path", "method"), [(PATH, "POST"), (f"{PATH}/{HOOK}", "DELETE")])
def test_cross_origin_preflight_has_no_cors_grant(setup, path, method):
    client, db = setup
    headers = {"Origin": "https://example.invalid", "Access-Control-Request-Method": method}
    for authorization, status in (({}, 401), (AUTH, 200)):
        response = client.options(path, headers=headers | authorization)
        assert response.status_code == status
        assert response.headers["Allow"] == "GET, HEAD, POST, PUT, DELETE, OPTIONS, TRACE, PATCH"
        assert "Accept-Patch" not in response.headers
        assert "Access-Control-Allow-Origin" not in response.headers
    assert not db["webhookConfig"].indexes


@pytest.mark.parametrize(("content_type", "body"), [
    ("application/x-www-form-urlencoded", b"url=fixture"),
    ("multipart/form-data; boundary=fixture",
     b'--fixture\r\nContent-Disposition: form-data; name="url"\r\n\r\nexample\r\n--fixture--\r\n'),
    ("text/plain", b"url=fixture"),
])
def test_unsupported_registration_content_type_respects_oauth_first(setup, content_type, body):
    client, db = setup
    media = {"Content-Type": content_type}
    for authorization, status, expected in (
        ({}, 401, CONTRACT["POST"]["failure"]["response"]["body"]),
        (AUTH, 200, UNKNOWN_ERROR),
    ):
        response = client.post(PATH, headers=media | authorization, content=body)
        assert (response.status_code, response.json()) == (status, expected)
    assert not db["webhookConfig"].indexes


def test_vendor_json_binds_encoded_body_for_registration(setup):
    client, _ = setup
    response = client.post(
        PATH, headers=AUTH | {"Content-Type": "application/vnd.example+json; charset=UTF-16"},
        content='{"url":"https://example.invalid/路径","events":["video.deleted"],"ignored":true}'.encode("utf-16"),
    )
    assert (response.status_code, response.json()["code"]) == (200, 0)
    assert response.json()["data"]["url"] == "https://example.invalid/路径"
    assert response.json()["data"]["events"] == ["video.deleted"]


@pytest.mark.parametrize(("method", "path", "operation"), [
    ("GET", PATH, "find"),
    ("POST", PATH, "insert_one"),
    ("DELETE", f"{PATH}/{HOOK}", "delete_one"),
])
def test_storage_failure_is_redacted_without_retry(setup, monkeypatch, method, path, operation):
    client, db = setup
    configs = db["webhookConfig"]
    calls = []

    def fail(value):
        calls.append(value)
        raise PyMongoError("fixture storage failure")

    monkeypatch.setattr(configs, operation, fail)
    response = client.request(method, path, headers=AUTH, json={} if method == "POST" else None)
    assert (response.status_code, response.json()) == (200, UNKNOWN_ERROR)
    assert response.headers["Content-Type"] == "application/json"
    assert len(calls) == 1
    assert configs.docs == []


@pytest.mark.parametrize(("method", "path"), [("DELETE", PATH), ("POST", f"{PATH}/{HOOK}")])
def test_unsupported_method_returns_legacy_error_without_accessing_config(setup, method, path):
    client, db = setup
    response = client.request(method, path, headers=AUTH)
    assert (response.status_code, response.json()) == (200, UNKNOWN_ERROR)
    assert not db["webhookConfig"].indexes


def publisher(events, send):
    db = Database()
    db["webhookConfig"] = WebhookCollection()
    db["webhookDelivery"] = WebhookCollection()
    db["video"].docs.extend([
        {"_id": "视频", "apiAppId": str(APP_A)}, {"_id": "normal"}, {"_id": "blank", "apiAppId": "  "},
    ])
    configs = db["webhookConfig"]
    config = {"_id": HOOK, "appId": str(APP_A), "status": "active", "url": "https://example.invalid",
              "events": events, "secret": EXAMPLE_SECRET}
    configs.docs.extend([
        config, config | {"_id": "other", "appId": str(APP_B)}, config | {"_id": "inactive", "status": "disabled"},
        config | {"_id": "wrong-event", "events": ["test.ping"]},
    ])
    tasks, waits = [], []
    service = build_event_publisher(lambda: db, clock=lambda: NOW, send=send, submit=tasks.append, sleep=waits.append)
    return service, db, tasks, waits


@pytest.mark.parametrize(("method", "params", "event", "data"), [
    ("publish_video_upload_completed", ("user",), "video.upload.completed", '{"videoId":"视频","userId":"user"}'),
    ("publish_transcode_completed", ("job", "1080p"), "video.transcode.completed",
     '{"videoId":"视频","transcodeId":"job","resolution":"1080p"}'),
    ("publish_transcode_completed", ("job", "\x0b\x85\u2028\\u000b"), "video.transcode.completed",
     r'{"videoId":"视频","transcodeId":"job","resolution":"\u000B\u0085\u2028\\u000b"}'),
    ("publish_transcode_failed", (None,), "video.transcode.failed", '{"videoId":"视频"}'),
    ("publish_video_deleted", (), "video.deleted", '{"videoId":"视频"}'),
])
def test_event_payload_filtering_and_signature(method, params, event, data):
    calls = []

    def send(url, body, headers, **timeouts):
        calls.append((url, body, headers, timeouts))
        return 204, None

    service, db, tasks, waits = publisher([event, event], send)
    publish = getattr(service, method)
    for video_id in ("normal", "blank", "missing", "视频"):
        publish(video_id, *params)
    assert len(tasks) == 1 and not calls
    deliveries = db["webhookDelivery"]
    assert deliveries.indexes == ["webhookConfigId"]
    pending = deliveries.docs[0].copy()
    payload = f'{{"data":{data},"event":"{event}","timestamp":1704164645000}}'
    assert pending == {
        "_id": pending["_id"], "webhookConfigId": HOOK, "event": event, "payload": payload, "status": "pending",
        "attemptCount": 0, "createTime": NOW,
    }

    tasks[0]()
    body = payload.encode()
    signature = hmac.new(EXAMPLE_SECRET.encode(), body, "sha256").hexdigest()
    assert calls == [("https://example.invalid", body, {
        "Content-Type": "application/json", "X-Webhook-Signature": f"sha256={signature}", "X-Webhook-Event": event,
    }, {"connect_timeout": 10, "request_timeout": 15})]
    assert not waits
    assert deliveries.docs == [pending | {
        "status": "success", "attemptCount": 1, "httpStatusCode": 204, "lastAttemptTime": NOW,
    }]


@pytest.mark.parametrize("succeeds", [True, False])
def test_retry_schedule_and_persisted_status(succeeds):
    outcomes = iter([(503, "x" * 2100), OSError("offline"), (302, "redirect"), (429, "slow"),
                     (200 if succeeds else 500, "final")])

    def send(*args, **kwargs):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    service, db, tasks, waits = publisher(["video.deleted"], send)
    service.publish_video_deleted("视频")
    tasks[0]()
    assert waits == [2, 4, 8, 16]
    records = db["webhookDelivery"].writes
    assert len({record["_id"] for record in records}) == 1
    assert [record["attemptCount"] for record in records] == [0, 1, 2, 3, 4, 5] + ([] if succeeds else [5])
    assert [record["httpStatusCode"] for record in records[1:5]] == [503, 0, 302, 429]
    assert records[1]["responseBody"] == "x" * 2000
    assert records[2]["responseBody"] == "offline"
    assert all(record["status"] == "pending" for record in records[:-1])
    assert records[-1]["status"] == ("success" if succeeds else "failed")
    assert records[-1]["responseBody"] == "final" and records[-1]["lastAttemptTime"] == NOW


def test_request_construction_error_has_no_http_status():
    def send(*args, **kwargs):
        raise WebhookRequestError("invalid URI")

    service, db, tasks, waits = publisher(["video.deleted"], send)
    service.publish_video_deleted("视频")
    tasks[0]()
    record = db["webhookDelivery"].docs[0]
    assert record["status"] == "failed" and record["attemptCount"] == 5
    assert "httpStatusCode" not in record and "responseBody" not in record
    assert waits == [2, 4, 8, 16]


def test_each_subscription_has_its_own_pending_record_and_worker():
    def send(url, *args, **kwargs):
        return 200, url

    service, db, tasks, waits = publisher(["video.deleted"], send)
    configs = db["webhookConfig"].docs
    configs.append(configs[0] | {"_id": "second", "url": "https://second.invalid"})
    service.publish_video_deleted("视频")
    deliveries = db["webhookDelivery"].docs
    assert [row["status"] for row in deliveries] == ["pending", "pending"]
    for task in reversed(tasks):
        task()
    assert [(row["webhookConfigId"], row["responseBody"], row["status"]) for row in deliveries] == [
        (HOOK, "https://example.invalid", "success"), ("second", "https://second.invalid", "success"),
    ]
    assert not waits
