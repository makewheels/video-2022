"""Offline video DELETE through the Beijing SCF entry point."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from test_openapi_users import USER
from test_openapi_webhooks import NOW, Signer, build
from test_route_coverage import contract
from test_scf_upload_credentials import db as db

from video_serverless import backend_bootstrap, backend_scf
from video_serverless.ports.video_deletion import DeletionStep

GOLDEN = next(row for row in contract("openapi-v1") if row["source"] == "ApiVideoController.deleteVideo")


@pytest.mark.parametrize("case,status,code", [
    ("golden", 200, 0), ("anonymous", 401, 401), ("invalid", 401, 401),
    ("unbound", 200, 15), ("unknown", 200, 14), ("missing", 200, 22), ("other", 200, 23),
    ("failure", 200, 1), ("default", 200, 1), ("disabled", 200, 1), ("others", 200, 1),
    ("no_bucket", 200, 1), ("preview", 403, None), ("PATCH", 200, 1), ("POST", 200, 1),
    ("GET", 200, 0), ("collection", 200, 1), ("comments", 200, 1),
])
def test_delete(monkeypatch, db, case, status, code):
    success = GOLDEN["success"]
    video_id = success["request"]["path"]["videoId"]
    headers = success["request"]["headers"]
    db.oAuthToken.docs[0]["accessToken"] = success["precondition"]["accessToken"]
    db.video.docs[0]["_id"] = video_id
    store, objects = Mock(), Mock()
    snapshot = Mock(video_id=video_id, shared_raw_object=False, shared_raw_record=False)
    snapshot.object_keys.return_value = {DeletionStep.RAW_OBJECT: ("fake-raw",)}
    store.refresh_raw_references.return_value = snapshot
    store.begin.return_value = snapshot, "attempt"
    store.find_video.return_value = dict(uploaderId=USER)
    if case == "missing":
        store.find_video.return_value = None
    elif case == "other":
        store.find_video.return_value = dict(uploaderId="other")
    elif case == "failure":
        store.begin.side_effect = RuntimeError("private")
    elif case == "anonymous":
        headers = {}
    elif case == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    elif case in ("unbound", "unknown"):
        db.oAuthToken.docs[0]["userId"] = None if case == "unbound" else "unknown"
    elif case == "preview":
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")

    monkeypatch.setattr(backend_bootstrap, "MongoVideoDeletion", Mock(return_value=store))
    monkeypatch.setattr(backend_bootstrap, "OssVideoDeletion", Mock(return_value=objects))
    monkeypatch.setattr(Signer, "bucket", None if case == "no_bucket" else Mock(), raising=False)
    options = {"openapi_video_delete": case != "disabled"}
    if case == "default":
        options = {}
    elif case == "others":
        options = dict(video_admin=True, openapi_video_patch=True)
    app = build(db, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    path = "/api/v1/videos/" + video_id
    if case == "collection":
        path = "/api/v1/videos"
    elif case == "comments":
        path += "/comments"
    response = backend_scf.main_handler({
        "httpMethod": case if case.isupper() else "DELETE", "path": path,
        "headers": {"Host": "serverless.oneclick.video", **headers},
        "queryString": {"userId": "other", "videoId": "other"},
    }, None)
    assert response["statusCode"] == status
    if code is not None:
        body = json.loads(response["body"])
        assert body["code"] == code
    if code == 1 and case != "failure":
        assert body == {"code": 1, "message": "未知错误", "data": None}
    if case == "golden":
        assert body == success["response"]["body"]
        store.find_video.assert_called_once_with(video_id)
        store.begin.assert_called_once_with(video_id, USER)
        assert store.apply.call_args == call(DeletionStep.VIDEO, snapshot)
    elif case == "failure":
        assert body == {"code": 1, "message": "删除视频失败", "data": {"failedStep": "snapshot"}}
        assert store.mock_calls == [call.find_video(video_id), call.begin(video_id, USER)]
    elif case in ("missing", "other"):
        assert body["message"] == ("视频不存在" if case == "missing" else "视频与上传者不匹配")
        assert store.mock_calls == [call.find_video(video_id)]
    else:
        assert not store.mock_calls
    if case == "golden":
        assert objects.mock_calls == [call.exists("fake-raw"), call.delete("fake-raw")]
    else:
        assert not objects.mock_calls
    if case == "anonymous":
        assert body == GOLDEN["failure"]["response"]["body"]
    if case == "preview":
        runtime.assert_not_called()
