import json
from unittest.mock import MagicMock

import pytest
from test_backend_runtime import config as config
from test_fc_watch_notify import KEYS, OPTIONS, release

from video_serverless import backend_fc, backend_runtime
from video_serverless.business.youtube_covers import YOUTUBE_COVER_CALLBACK_PATH
from video_serverless.ports.request_identity import RequestMetadata

FLAG = "BACKEND_READ_ONLY_PREVIEW"
LIST = "/video/getPublicVideoList"


def test_release_preview_default():
    settings = dict.fromkeys((
        "SPRING_MONGODB_DATABASE", "SPRING_MONGODB_USERNAME", "SPRING_MONGODB_PASSWORD",
        "SPRING_MONGODB_HOST", "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID", "ALIYUN_OSS_VIDEO_SECRET_KEY",
        "CALLBACK_SECRET", "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
        "ALIYUN_CF_TRANSCODE_CPU_URL", "ALIYUN_CF_TRANSCODE_GPU_URL",
    ), "fixture") | {"V2_PLAYBACK_SIGNATURE_SECRET": "ab" * 32}
    for base in (release.PLACEHOLDER, "https://trigger.invalid"):
        for options in ({}, OPTIONS):
            env = release.runtime_env(settings | options, base)
            assert env[FLAG] == "true"
            assert not env.keys() & {*KEYS, "ENABLE_WATCH_LOG", "ENABLE_FEISHU_WATCH_NOTIFY"}
    with pytest.raises(release.DeploymentError):
        release.runtime_env(settings | {FLAG: "no"}, release.PLACEHOLDER)


@pytest.fixture
def preview(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    runtime = MagicMock()
    monkeypatch.setattr(backend_fc, "get_runtime", runtime)
    return runtime


@pytest.mark.parametrize("event", [
    *({"method": "GET", "path": path} for path in (
        YOUTUBE_COVER_CALLBACK_PATH, "/watchController/addWatchLog", "/heartbeat/add",
        "/session/requestSessionId", "/api/v1/users", LIST + "/", "/unknown")),
    *({"httpMethod": method, "path": LIST} for method in ("POST", "HEAD", "OPTIONS", "DELETE")),
    {"method": "GET", "path": "/heartbeat/add", "rawPath": LIST},
    {"method": "GET", "path": LIST, "payload": '{"action":"timer"}'},
    {"path": LIST}, {"method": "GET", "path": LIST, "triggerName": "timer"},
    {"method": "GET", "rawPath": LIST, "action": "recover"},
    {"method": "POST", "requestContext": {"http": {"method": "GET", "path": LIST}}},
])
def test_reject_before_runtime(preview, event):
    assert backend_fc.handler(event, None)["statusCode"] == 403
    preview.assert_not_called()


def test_health_and_private_events(preview):
    assert backend_fc.handler({"method": "GET", "path": "/healthz"}, None)["statusCode"] == 200
    with pytest.raises(ValueError, match="HTTP only"):
        backend_fc.handler({"triggerTime": "now"}, None)
    preview.assert_not_called()


def test_public_list_without_journals(preview, config, monkeypatch):
    db = MagicMock(spec_set=["get_collection"])
    video = MagicMock(spec_set=["find", "count_documents"])
    video.find.return_value.sort.return_value.skip.return_value.limit.return_value.__iter__.return_value = [
        {"_id": "item", "visibility": "PUBLIC", "coverId": "cover", "uploaderId": "user"}]
    video.count_documents.return_value = 1
    cover = MagicMock(spec_set=["find"])
    cover.find.return_value = [{"_id": "cover", "key": "key"}]
    user = MagicMock(spec_set=["find_one"])
    user.find_one.return_value = None
    collections = {"video": video, "cover": cover, "user": user}
    db.get_collection.side_effect = lambda name, **kwargs: collections[name]
    bucket = MagicMock(spec_set=["sign_url"])
    bucket.sign_url.return_value = "https://fixture.invalid/key"
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: bucket)
    runtime = backend_runtime.build_from_env(config | OPTIONS | {FLAG: "true"})
    preview.return_value = runtime
    app = runtime.application
    assert app.viewing.watch_logs is app.cloud_callback is None
    assert YOUTUBE_COVER_CALLBACK_PATH not in app.routing.methods
    assert app.dispatch(RequestMetadata("GET", "/heartbeat/add", "", "")).response.status == 403
    db.get_collection.assert_not_called()
    event = {"requestContext": {"http": {"method": "GET", "path": LIST}}, "rawQueryString": "skip=0&limit=1"}
    data = json.loads(backend_fc.handler(event, None)["body"])["data"]
    assert data["total"] == 1 and data["list"][0]["coverUrl"] == bucket.sign_url.return_value
    video.find.assert_called_once_with({"visibility": "PUBLIC"})
    video.count_documents.assert_called_once_with({"visibility": "PUBLIC"})
    bucket.sign_url.assert_called_once_with("GET", "key", 7200, slash_safe=True)
    video.find.side_effect = RuntimeError("fixture")
    assert json.loads(backend_fc.handler(event, None)["body"])["code"] == 1
    assert {call.args[0] for call in db.get_collection.call_args_list} == collections.keys()


def test_legacy_health_contract_and_host_guard(preview):
    event = {"rawPath": "/healthCheck", "httpMethod": "GET"}
    reply = backend_fc.handler(event, None)
    assert reply["statusCode"] == 200 and reply["body"].startswith("ok ") and reply["body"][3:].isdigit()
    assert backend_fc.handler(event | {"headers": {"Host": "oneclick.video"}}, None)["statusCode"] == 421
    preview.assert_not_called()


def test_invalid_runtime_flag_fails_closed(preview, monkeypatch):
    monkeypatch.setenv(FLAG, "typo")
    with pytest.raises(ValueError, match=FLAG):
        backend_fc.handler({"method": "GET", "path": LIST}, None)
    preview.assert_not_called()
