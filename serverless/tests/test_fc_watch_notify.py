import json
from unittest.mock import MagicMock

import pytest
from test_backend_release import release
from test_backend_runtime import config as config

from video_serverless import backend_fc, backend_runtime
from video_serverless.watch_log_application import WATCH_LOG_ROUTE

BASE = "https://v2.oneclick.video"
KEYS = ("VIDEO_FEISHU_APP_ID", "VIDEO_FEISHU_APP_SECRET", "VIDEO_FEISHU_CHAT_ID")
OPTIONS = dict(zip(KEYS, ("app-fixture", "private-fixture", "chat-fixture"), strict=True),
               ENABLE_WATCH_LOG="true", ENABLE_FEISHU_WATCH_NOTIFY="true", PUBLIC_BASE_URL=BASE)


def test_release_options():
    assert release.watch_options(dict.fromkeys(KEYS, "unused")) == {}
    assert release.watch_options(OPTIONS) == OPTIONS
    for key in KEYS:
        assert not set(KEYS).intersection(release.watch_options(OPTIONS | {key: " "}))
    for base in ("https://oneclick.video", "https://v2.oneclick.video@oneclick.video"):
        with pytest.raises(release.DeploymentError):
            release.watch_options(OPTIONS | {"PUBLIC_BASE_URL": base})


@pytest.fixture
def database(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    db.get_collection.side_effect = lambda name: getattr(db, name)
    db.video.find_one.return_value = {"_id": "video", "title": "fixture-title", "status": "READY"}
    db.video.find_one_and_update.return_value = {"watch": {"watchCount": 7}}
    db.watchLog.find_one.return_value = None
    return db


def test_gates(database, config):
    build = backend_runtime.build_from_env
    assert WATCH_LOG_ROUTE not in build(config | dict.fromkeys(KEYS, "unused")).application.routing.methods
    for key in KEYS + ("ENABLE_FEISHU_WATCH_NOTIFY",):
        options = OPTIONS.copy()
        del options[key]
        assert build(config | options).application.viewing.watch_logs.logs.notify is None
    with pytest.raises(ValueError):
        build(config | {"PUBLIC_BASE_URL": "https://oneclick.video"})


def invoke():
    return backend_fc.handler({"requestContext": {"http": {"path": WATCH_LOG_ROUTE, "method": "GET",
                                                           "sourceIp": "192.0.2.1"}},
                               "rawQueryString": "videoId=video&sessionId=session&videoStatus=READY"}, None)


def test_fc_success_and_replay(database, config, monkeypatch):
    runtime = backend_runtime.build_from_env(config | OPTIONS)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    post = MagicMock(side_effect=[{"tenant_access_token": "temporary-fixture"}, {}])
    monkeypatch.setattr("video_serverless.adapters.feishu_watch._post", post)
    assert json.loads(invoke()["body"])["code"] == 0
    assert post.call_count == 2
    card = post.call_args.args[1]["content"]
    assert "fixture-title" in card and "观看次数：7" in card and "v2.oneclick.video" in card
    database.watchLog.find_one.return_value = {"_id": "existing"}
    assert json.loads(invoke()["body"])["code"] == 0
    assert post.call_count == 2
    database.video.find_one_and_update.assert_called_once()


@pytest.fixture
def enabled(database, config, monkeypatch):
    runtime = backend_runtime.build_from_env(config | OPTIONS)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    post = MagicMock()
    monkeypatch.setattr("video_serverless.adapters.feishu_watch._post", post)
    return post


@pytest.mark.parametrize("failure", ["save", "increment", "missing", "not_ready", "no_count", "race"])
def test_no_send_after_failure_or_duplicate(enabled, database, failure):
    from pymongo.errors import DuplicateKeyError

    if failure == "save":
        database.watchLog.insert_one.side_effect = RuntimeError()
    if failure == "increment":
        database.video.find_one_and_update.side_effect = RuntimeError()
    if failure == "missing":
        database.video.find_one.return_value = None
    if failure == "not_ready":
        database.video.find_one.return_value["status"] = "CREATED"
    if failure == "no_count":
        database.video.find_one_and_update.return_value = None
    if failure == "race":
        database.watchLog.find_one.side_effect = [None, {"_id": "winner"}]
        database.watchLog.insert_one.side_effect = DuplicateKeyError("concurrent insert")
    response = invoke()
    enabled.assert_not_called()
    if failure == "race":
        assert json.loads(response["body"])["code"] == 0
        database.video.find_one_and_update.assert_not_called()


@pytest.mark.parametrize("step", ["auth", "send"])
def test_transport_errors_do_not_escape(enabled, step, caplog, capsys):
    responses = [{"tenant_access_token": "temporary-fixture"}] if step == "send" else []
    enabled.side_effect = [*responses, TimeoutError("private-fixture fixture-title")]
    result = invoke()
    assert json.loads(result["body"])["code"] == 0
    assert enabled.call_count == len(responses) + 1
    output = caplog.text + str(capsys.readouterr()) + str(result)
    assert all(value not in output for value in ("private-fixture", "fixture-title", "temporary-fixture"))


def test_card_hides_sensitive_fields(enabled, database):
    database.video.find_one.return_value["title"] = "Bearer private-fixture"
    enabled.side_effect = [{"tenant_access_token": "temporary-fixture"}, {}]
    invoke()
    assert "已隐藏" in enabled.call_args.args[1]["content"]
    assert "private-fixture" not in enabled.call_args.args[1]["content"]


@pytest.mark.parametrize("status,body", [(302, b""), (200, b'{"code":1}'), (200, b"{}")])
def test_fixed_transport(monkeypatch, status, body):
    from video_serverless.adapters import feishu_watch

    factory = MagicMock()
    monkeypatch.setattr(feishu_watch, "HTTPSConnection", factory)
    connection = factory.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = status
    response.read.return_value = body
    with pytest.raises(RuntimeError, match="^Watch notification rejected$"):
        feishu_watch._post("fixture", {}, "temporary-fixture")
    factory.assert_called_once_with("open.feishu.cn", timeout=1)
    connection.request.assert_called_once()
    assert connection.request.call_args.args[3]["Authorization"] == "Bearer temporary-fixture"
    connection.close.assert_called_once()


def test_v2_release_mapping():
    env = release.runtime_env(OPTIONS | {"BACKEND_READ_ONLY_PREVIEW": "false"} | dict.fromkeys((
        "SPRING_MONGODB_DATABASE", "SPRING_MONGODB_USERNAME", "SPRING_MONGODB_PASSWORD",
        "SPRING_MONGODB_HOST", "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID", "ALIYUN_OSS_VIDEO_SECRET_KEY",
        "CALLBACK_SECRET", "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
        "ALIYUN_CF_TRANSCODE_CPU_URL", "ALIYUN_CF_TRANSCODE_GPU_URL",
    ), "fixture") | {"V2_PLAYBACK_SIGNATURE_SECRET": "ab" * 32}, release.PLACEHOLDER)
    assert env["BACKEND_HTTP_ONLY"] == "true"
    assert env.items() >= OPTIONS.items()
    assert env["COVER_ACCESS_BASE_URL"] == env["INTERNAL_BASE_URL"] == BASE
    assert {key for key in env if key.startswith("ENABLE_")} == {"ENABLE_WATCH_LOG", "ENABLE_FEISHU_WATCH_NOTIFY"}


def test_http_only_release_blocks_private_recovery(monkeypatch):
    monkeypatch.setenv("BACKEND_HTTP_ONLY", "true")
    runtime = MagicMock()
    monkeypatch.setattr(backend_fc, "get_runtime", runtime)
    for event in ({"triggerTime": "now"}, {"action": "recover"}, {"action": "local-scan"}):
        with pytest.raises(ValueError, match="HTTP only"):
            backend_fc.handler(event, None)
    runtime.assert_not_called()


def test_wrong_host_cannot_write(enabled, database):
    response = backend_fc.handler({"rawPath": WATCH_LOG_ROUTE, "headers": {"Host": "ONECLICK.video:443"},
                                   "rawQueryString": "videoId=video&sessionId=session&videoStatus=READY"}, None)
    assert response["statusCode"] == 421
    database.watchLog.insert_one.assert_not_called()
    enabled.assert_not_called()


def test_trigger_cannot_smoke_legacy_site(monkeypatch):
    monkeypatch.setattr(release, "optional", lambda *args: {
        "triggerConfig": '{"authType":"anonymous"}', "httpTrigger": {"urlInternet": "https://oneclick.video"}})
    with pytest.raises(release.DeploymentError):
        release.trigger_url(None)


def test_different_sessions_have_distinct_claims(enabled, database):
    enabled.side_effect = [{"tenant_access_token": "temporary-fixture"}, {}] * 2
    invoke()
    backend_fc.handler({"rawPath": WATCH_LOG_ROUTE,
                        "rawQueryString": "videoId=video&sessionId=second&videoStatus=READY"}, None)
    first, second = database.watchLog.insert_one.call_args_list
    assert first.args[0]["_id"] != second.args[0]["_id"]
    assert enabled.call_count == 4


def test_non_ready_request_skips_notification(enabled, database):
    backend_fc.handler({"rawPath": WATCH_LOG_ROUTE,
                        "rawQueryString": "videoId=video&sessionId=session&videoStatus=CREATED"}, None)
    enabled.assert_not_called()
    database.video.find_one_and_update.assert_not_called()
