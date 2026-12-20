import json
from unittest.mock import MagicMock

import pytest
from test_backend_runtime import config as config
from test_fc_watch_notify import OPTIONS, release
from test_preview_projection import PROJECTIONS

from video_serverless import backend_fc, backend_runtime
from video_serverless.business.youtube_covers import YOUTUBE_COVER_CALLBACK_PATH
from video_serverless.ports.request_identity import RequestMetadata

FLAG = "BACKEND_READ_ONLY_PREVIEW"
LIST = "/video/getPublicVideoList"
READ = {"V2_PREVIEW_MONGODB_URI": "mongodb://reader:fixture@localhost",
        "V2_PREVIEW_MONGODB_DATABASE": "fixture", "V2_PREVIEW_COVER_BASE_URL": "https://covers.invalid"}


def test_release_preview_default(config):
    for base in (release.PLACEHOLDER, "https://trigger.invalid"):
        for options in ({}, OPTIONS | config | {FLAG: "true"}):
            env = release.runtime_env(READ | options, base)
            assert env == READ | {FLAG: "true", "BACKEND_HTTP_ONLY": "true"}
    for key in READ:
        with pytest.raises(release.DeploymentError):
            release.runtime_env(config | READ | {FLAG: "true", key: " "}, release.PLACEHOLDER)
        with pytest.raises(ValueError):
            backend_runtime.build_from_env(config | READ | {FLAG: "true", key: ""})
    with pytest.raises(release.DeploymentError):
        release.runtime_env(READ | {FLAG: "no"}, release.PLACEHOLDER)


@pytest.fixture
def preview(monkeypatch, config):
    monkeypatch.delenv(FLAG, raising=False)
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
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: pytest.fail("OSS"))
    runtime = backend_runtime.build_from_env(config | OPTIONS | READ | {FLAG: "true"})
    preview.return_value = runtime
    app = runtime.application
    assert app.dispatch(RequestMetadata("GET", "/heartbeat/add", "", "")).response.status == 403
    db.get_collection.assert_not_called()
    event = {"requestContext": {"http": {"method": "GET", "path": LIST}}, "rawQueryString": "skip=0&limit=1"}
    data = json.loads(backend_fc.handler(event, None)["body"])["data"]
    assert data["total"] == 1 and data["list"][0]["coverUrl"] == "https://covers.invalid/key"
    video.find.assert_called_once_with({"visibility": "PUBLIC"}, projection=PROJECTIONS["video"])
    video.count_documents.assert_called_once_with({"visibility": "PUBLIC"})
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


@pytest.mark.parametrize("origin", ["http://covers.invalid", "https://oneclick.video",
                                    "https://user@covers.invalid", "https://covers.invalid/?token=fixture"])
def test_preview_rejects_unsafe_cover_origin(origin):
    settings = READ | {"V2_PREVIEW_COVER_BASE_URL": origin}
    with pytest.raises(release.DeploymentError):
        release.runtime_env(settings, release.PLACEHOLDER)
    with pytest.raises(ValueError):
        backend_runtime.build_from_env(settings)


@pytest.mark.parametrize("authority", [
    "covers.invalid:99999", "covers.invalid:65536", "covers.invalid:", "covers.invalid:0",
    "cov ers.invalid", "covers.invalid ", "cov\u00a0ers.invalid", "cov\x01ers.invalid",
    "covers.invalid\x7f", "covers.invalid?", "covers.invalid/#",
    "covers.invalid:4\t43", "covers.invalid:abc", "covers.invalid:-1", "[::1]:", "[::1]:0", "[fixture]", "[::1",
])
def test_scf_preview_rejects_invalid_origin_before_mongo(monkeypatch, authority):
    from index import main_handler

    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    for key, value in READ.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv("V2_PREVIEW_COVER_BASE_URL", "https://" + authority)
    with pytest.raises(ValueError, match="^Invalid preview cover origin$"):
        main_handler({"httpMethod": "GET", "path": LIST, "queryString": {"skip": "0", "limit": "1"}})
    probe.assert_not_called()


@pytest.mark.parametrize("authority", [
    "covers.invalid", "covers.invalid:1", "covers.invalid:443/", "[::1]", "[::1]:65535",
])
def test_preview_valid_cover_ports(monkeypatch, authority):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    backend_runtime.build_from_env(READ | {FLAG: "true", "V2_PREVIEW_COVER_BASE_URL": "https://" + authority})
    probe.assert_called_once()


@pytest.mark.parametrize("char", [" ", ".", "$", "/", "\\", "\x00", '"'])
def test_preview_invalid_database_before_probe(monkeypatch, char):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    settings = READ | {FLAG: "true", "V2_PREVIEW_MONGODB_DATABASE": f"private{char}fixture"}
    with pytest.raises(ValueError) as error:
        backend_runtime.build_from_env(settings)
    assert str(error.value) == "Invalid preview MongoDB database"
    probe.assert_not_called()


@pytest.mark.parametrize("name", ["预览-db_1", "$external"])
def test_preview_preserves_database(monkeypatch, name):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    backend_runtime.build_from_env(READ | {FLAG: "true", "V2_PREVIEW_MONGODB_DATABASE": name})
    probe.assert_called_once_with(READ["V2_PREVIEW_MONGODB_URI"], name)


@pytest.mark.parametrize("uri", [
    "private.invalid:27017", "https://private.invalid", "mongodb://", "mongodb+srv:///db",
    "mongodb://reader:fixture@?authSource=admin", "mongodb://:27017", "mongodb://[]:27017",
    "mongodb://first.invalid,,last.invalid", "mongodb://first.invalid,:27017/db",
    "mongodb://private.invalid/db?appName=a\x00b", "mongodb://private.invalid\n",
    "mongodb://reader:\tfixture@private.invalid", "mongodb://private.invalid/\x7f",
])
def test_preview_invalid_uri_before_probe(monkeypatch, uri):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    with pytest.raises(ValueError) as error:
        backend_runtime.build_from_env(READ | {FLAG: "true", "V2_PREVIEW_MONGODB_URI": uri})
    assert str(error.value) == "Invalid preview MongoDB URI"
    probe.assert_not_called()


@pytest.mark.parametrize("uri", [
    "mongodb://reader%40test:p%2F%3A%40@first.invalid:27017,[::1]:27018/db?replicaSet=rs&tls=true",
    "mongodb+srv://cluster.invalid/?authSource=admin&appName=a%20b",
    "mongodb://[2001:db8::1]?readPreferenceTags=a:b,c:d",
])
def test_preview_preserves_uri(monkeypatch, uri):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    backend_runtime.build_from_env(READ | {FLAG: "true", "V2_PREVIEW_MONGODB_URI": uri})
    probe.assert_called_once_with(uri, READ["V2_PREVIEW_MONGODB_DATABASE"])
