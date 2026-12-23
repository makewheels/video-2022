"""OpenAPI upload credentials through the Beijing SCF event entry point."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_openapi_users import USER, OpenAPIDatabase, VideoCollection
from test_openapi_webhooks import APP_A, APP_TOKEN, AUTH, NOW, SUCCESS, build

from video_serverless import backend_scf


@pytest.fixture
def db(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = OpenAPIDatabase()
    db.client = SimpleNamespace(topology_description=SimpleNamespace(
        has_known_servers=True, known_servers=[SimpleNamespace(server_type_name="Standalone")]))
    db.oAuthApp.docs.append({"_id": APP_A, "status": "active"})
    db.oAuthToken.docs.append(dict(accessToken=APP_TOKEN, appId=str(APP_A), userId=USER, expiresAt=NOW))
    db.user.docs.append({"_id": USER, "createTime": NOW, "phone": "00000000000"})
    db.video.docs.append(dict(_id="video", uploaderId=USER, rawFileId="raw"))
    db["file"] = VideoCollection()
    db.file.docs.append(dict(_id="raw", uploaderId=USER, key="raw-key", provider="fake"))
    return db


@pytest.mark.parametrize("case,status,code", [
    ("success", 200, 0), ("other", 200, 23), ("missing", 200, 22),
    ("invalid", 401, 401), ("unbound", 200, 15), ("unknown", 200, 14),
    ("foreign_file", 200, 33), ("missing_file", 200, 31), ("no_raw", 200, 31),
    ("default", 404, None), ("disabled", 404, None), ("preview", 403, None),
])
def test_credentials(monkeypatch, db, case, status, code):
    objects = Mock()
    objects.upload_credentials.return_value = SimpleNamespace(
        bucket="bucket", key="raw-key", endpoint="endpoint", access_key_id="id",
        secret_key="secret", session_token="session", expiration="expiry")
    headers = AUTH
    if case == "other":
        db.video.docs[0]["uploaderId"] = "other"
    elif case == "missing":
        db.video.docs.clear()
    elif case == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    elif case in ("unbound", "unknown"):
        db.oAuthToken.docs[0]["userId"] = None if case == "unbound" else "unknown"
    elif case == "foreign_file":
        db.file.docs[0]["uploaderId"] = "other"
    elif case == "no_raw":
        db.video.docs[0].pop("rawFileId")
    elif case == "missing_file":
        db.file.docs.clear()
    elif case == "preview":
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    options = {} if case == "default" else {"upload_objects": None if case == "disabled" else objects}
    app = build(db, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    response = backend_scf.main_handler({
        "httpMethod": "POST", "path": "/api/v1/videos/video/upload-credentials",
        "headers": {"Host": "serverless.oneclick.video", **headers},
        "queryStringParameters": {"fileId": "ignored"},
    }, None)
    assert response["statusCode"] == status
    if code is not None:
        assert json.loads(response["body"])["code"] == code
    if case == "success":
        objects.upload_credentials.assert_called_once_with("raw-key")
        assert json.loads(response["body"]) == SUCCESS | {"data": dict(
            bucket="bucket", key="raw-key", endpoint="endpoint", accessKeyId="id",
            secretKey="secret", sessionToken="session", expiration="expiry", provider="fake")}
    else:
        objects.upload_credentials.assert_not_called()
    if case == "preview":
        runtime.assert_not_called()
