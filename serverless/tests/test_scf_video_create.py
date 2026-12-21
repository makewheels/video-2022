"""Offline OpenAPI creation through the Beijing SCF entry point."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from test_openapi_users import USER, insert_video
from test_openapi_webhooks import NOW, build
from test_route_coverage import contract
from test_scf_upload_credentials import db as db

from video_serverless import backend_scf, upload_bootstrap

GOLDEN = next(row for row in contract("openapi-v1") if row["source"] == "ApiVideoController.createVideo")
BASE = "https://example.invalid"


@pytest.mark.parametrize("case,status,code", [
    ("golden", 200, 0), ("forged", 200, 0), ("anonymous", 401, 401), ("invalid", 401, 401),
    ("unknown", 200, 14), ("unbound", 200, 15), ("preview", 403, None),
    ("videoType", 200, 21), ("rawFilename", 200, 21), ("size", 200, 21), ("zero", 200, 21),
    ("ttl", 200, 1), ("bad_size", 200, 1), ("malformed", 200, 1), ("youtube", 200, 1),
    ("default", 200, 1), ("disabled", 200, 1), ("missing", 200, 1),
    ("GET", 200, 0), ("PATCH", 200, 1), ("DELETE", 200, 1), ("detail", 200, 1),
])
def test_create(monkeypatch, db, case, status, code):
    success = GOLDEN["success"]
    db.oAuthToken.docs[0]["accessToken"] = success["precondition"]["accessToken"]
    headers = success["request"]["headers"]
    payload = success["request"]["json"].copy()
    if case == "GET":
        db.video.docs[0]["uploaderId"] = "other"
        insert_video(db, "mine")
    elif case == "anonymous":
        headers = {}
    elif case == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    elif case in ("unbound", "unknown"):
        db.oAuthToken.docs[0]["userId"] = None if case == "unbound" else "unknown"
    elif case == "preview":
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    elif case == "forged":
        payload.update(user={"id": "other"}, uploaderId="other", ownerId="other", transcodeMode="LOCAL")
    elif case == "ttl":
        payload["ttl"] = {}
    elif case in payload:
        del payload[case]
    elif case in ("zero", "bad_size"):
        payload["size"] = 0 if case == "zero" else "bad"
    elif case == "youtube":
        payload["videoType"] = "YOUTUBE"

    writes, ids = Mock(), Mock()
    expected = success["response"]["body"]["data"]
    ids.long_id.side_effect = [expected["videoId"], expected["fileId"]]
    ids.short_id.return_value = expected["watchId"]
    monkeypatch.setattr(upload_bootstrap, "MongoCreationWrites", Mock(return_value=writes))
    monkeypatch.setattr(upload_bootstrap, "build_upload_identifiers", Mock(return_value=ids))
    options = {} if case == "default" else {"openapi_video_create": case != "disabled"}
    app = build(db, creation_base_url=None if case == "missing" else BASE, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    response = backend_scf.main_handler({
        "httpMethod": case if case.isupper() else "POST",
        "path": "/api/v1/videos" + ("/video" if case == "detail" else ""),
        "headers": {"Host": "serverless.oneclick.video", "Content-Type": "application/json",
                    "X-User-Id": "other", **headers},
        "queryString": {"userId": "other"},
        "body": "{" if case == "malformed" else json.dumps(payload),
    }, None)
    assert response["statusCode"] == status
    if case == "preview":
        runtime.assert_not_called()
    else:
        body = json.loads(response["body"])
        assert body["code"] == code
    if case == "GET":
        assert [row["id"] for row in body["data"]["list"]] == ["mine"]
    if case in ("golden", "forged"):
        url = BASE + "/w?v=" + expected["watchId"]
        assert body == {**success["response"]["body"], "data": dict(expected, watchUrl=url, shortUrl=url)}
        video = writes.save_video.call_args.args[0]
        raw = writes.save_file.call_args.args[0]
        assert writes.mock_calls == [call.save_file(raw), call.save_video(video), call.save_file(raw)]
        assert video["ownerId"] == video["uploaderId"] == raw["uploaderId"] == USER
        assert video["transcodeMode"] == "AUTO" and video["storageStatus"]["permanent"]
        assert raw["rawFilename"] == payload["rawFilename"]
        assert video["rawFileId"] == expected["fileId"] and raw["videoId"] == expected["videoId"]
    else:
        assert not writes.mock_calls and not ids.mock_calls
