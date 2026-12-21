"""Offline audit of the Java route inventory against opt-in HTTP composition."""

import json
import re
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_backend_runtime import config as config
from test_developer_accounts import seed
from test_developer_apps import NOW, Database, call

from video_serverless import backend_runtime
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.cloud_task_callback_application import CloudTaskCallbackApplication
from video_serverless.developer_application import build_developer_application
from video_serverless.ports.request_identity import RequestMetadata

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "docs/requirements/2026-10-14-serverless-backend/overview/routes.md"
CONTRACTS = ROOT / "serverless/contracts"


def routes():
    for section in INVENTORY.read_text(encoding="utf-8").split("\n## ")[1:]:
        module = re.search(r"\[server/(\w+)/", section)[1]
        for method, path in re.findall(r"^\| ([A-Z]+)[^|]*\| `([^`]+)`", section, re.M):
            yield module, method, path


@pytest.fixture(scope="module")
def backend():
    db = Database()
    return build_backend_application(
        database_provider=lambda: db, urls=SimpleNamespace(bucket=object()), profile="prod",
        local_clock=lambda: NOW, display_timezone=UTC, worker=1, datacenter=1,
        avatar_objects=Mock(), playback_signature_secret="fixture", internal_base_url="https://backend.invalid",
        ip_locations=Mock(), creation_base_url="https://backend.invalid", upload_objects=Mock(),
        local_cover_access_base_url="https://covers.invalid", local_transcode_registration=True,
        public_comment_reads=True, comment_writes=True, video_reactions=True, subscription_reads=True,
        subscription_writes=True, notification_reads=True, notification_writes=True, raw_completion_queue=Mock(),
        cloud_callback=CloudTaskCallbackApplication(callbacks=Mock(), secret="fixture"),
        share_links=True, playlist_crud=True, traffic_statistics=True, video_admin=True,
        openapi_video_create=True, openapi_video_patch=True, openapi_video_delete=True, object_metadata=Mock(),
        file_redirects=Mock(), app_version_admin_key="fixture", openapi_webhooks=True, oauth_exchange=True,
    )


def send(app, method, template, *, parameters=()):
    path = re.sub(r"\{\w+\}|\*\*", "sample", template)
    if path == "/cover/youtubeUploadFinishCallback":
        parameters = (("coverId", "sample"),)
    request = RequestMetadata(method=method, path=path, url="https://backend.invalid" + path,
                              remote_addr="127.0.0.1", headers=(("Content-Type", "application/json"),),
                              parameters=parameters)
    return app.dispatch(request=request)


def contract(name, folder="developer-auth"):
    return json.loads((CONTRACTS / folder / (name + ".json")).read_text(encoding="utf-8"))


VIDEO = {(method, path) for module, method, path in routes() if module == "video"}
AUTH = {(row["method"], row["path"]) for name in ("developer-account", "legacy-app", "oauth", "openapi-v1")
        for row in contract(name)}
SPA = {("ANY", path) for path in ("/login", "/auth/**", "/upload", "/edit/**", "/watch/**", "/youtube",
                                  "/statistics", "/my-videos", "/channel/**", "/settings")}
# The inventory counts both annotations on ExceptionController.getById. The OSS controller
# no longer exists in the Java tree. Private scan events do not expose finishTranscode.
OUTSIDE_BACKEND = SPA | {
    ("GET", "/exceptionLog"), ("GET", "/oss-log/generateOssAccessLog"), ("GET", "/healthCheck"),
    ("POST", "/transcode/aliyunCloudFunctionTranscodeCallback"), ("POST", "/transcode/local/finishTranscode"),
    ("GET", "/video/getMyVideoList"), ("GET", "/video/getRawFileDownloadUrl"),
}
SPECIAL = {("GET", "/share/s/{shortCode}"), ("GET", "/file/getOssObjectMetadataByKey")}
STATIC = VIDEO - AUTH - OUTSIDE_BACKEND - SPECIAL
BILLS = {("GET", "/bill/getMyBillList"), ("GET", "/bill/getBillById")}


def test_inventory_matches_contracts_by_module():
    youtube = {(method, path) for module, method, path in routes() if module == "youtube"}
    assert len(VIDEO) == 142 and len(youtube) == 6 and len(list(routes())) == 148
    assert youtube == {(row["method"], row["path"].partition("?")[0]) for row in contract("cases", "youtube")}
    assert len(AUTH) == 46
    assert AUTH == {(method, path) for method, path in VIDEO if path.startswith(("/developer/", "/oauth/", "/api/"))}


def test_inventory_controller_sources():
    declared = set(re.findall(r"\[(server/[^\]]+Controller\.java)\]", INVENTORY.read_text(encoding="utf-8")))
    current = {path.relative_to(ROOT).as_posix() for module in ("video", "youtube")
               for path in (ROOT / "server" / module / "src/main/java").rglob("*Controller.java")}
    assert declared - current == {
        "server/video/src/main/java/com/github/makewheels/video2022/oss/osslog/OssLogController.java",
    }
    assert current <= declared


def test_assembled_methods_and_token_interceptor(backend):
    assert {(method or "ANY", path) for path, method in backend.routing.methods.items()} == STATIC | BILLS
    java = ROOT / "server/video/src/main/java/com/github/makewheels/video2022/springboot/interceptor"
    source = (java / "InterceptorConfiguration.java").read_text(encoding="utf-8")
    check = source.split("registry.addInterceptor(getCheckTokenInterceptor())")[1].split(";")[0]
    paths = set(re.findall(r'\.addPathPatterns\("([^"]+)"\)', check))
    assert paths - backend.routing.methods.keys() == {
        "/save-token.html", "/transcode/local/finishTranscode", "/video/getMyVideoList",
    }
    # Existing Python-only protections are intentional boundaries of this audit.
    assert backend.routing.protected == (paths & backend.routing.methods.keys()) | {
        "/video/updateWatchSettings", "/bill/getMyBillList", "/bill/getBillById",
    }


@pytest.mark.parametrize("default", [True, False])
def test_anonymous_dispatch_and_journal(backend, default_app, default):
    app = default_app if default else backend
    for method, path in sorted(STATIC | BILLS):
        if default and path not in app.routing.methods:
            continue
        for verb in ("GET", "POST", "PATCH") if method == "ANY" else (method,):
            result = send(app, verb, path)
            if path in app.routing.protected:
                assert result.response.status == 401 and result.journal_status == "not_started", path
                assert json.loads(result.response.body) == {"code": 401, "message": "请先登录"}, path
            elif path in {"/app/publishVersion", "/transcode/cloudFunctionCallback",
                          "/cover/youtubeUploadFinishCallback"}:
                assert result.response.status == 403 and result.journal_status == "not_started", path
            else:
                # Empty input can fail binding. It must still enter the expected request lifecycle.
                assert result.response.status == 200, path
                expected = "skipped" if path in {"/file/access", "/heartbeat/add"} else "saved"
                assert result.journal_status == expected, path


def test_separate_dispatch_and_unmounted_routes(backend):
    assert send(backend, "GET", "/file/getOssObjectMetadataByKey").response.status == 401
    short = send(backend, "GET", "/share/s/{shortCode}")
    assert short.response.status == 404 and short.journal_status == "saved"
    for method, path in OUTSIDE_BACKEND | {pair for pair in AUTH if pair[1].startswith("/developer/")}:
        result = send(backend, "GET" if method == "ANY" else method, path)
        assert result.response.status == 404 and result.journal_status == "not_started", path


@pytest.fixture
def default_app(config, monkeypatch):
    db = Database()
    db.with_options = lambda **options: db
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    return backend_runtime.build_from_env(config).application


@pytest.mark.parametrize("default", [True, False])
def test_openapi_contract_auth(backend, default_app, default):
    app = default_app if default else backend
    # Method rejection on a known path is distinct from a missing path. Neither is OAuth coverage.
    unmapped = set()
    rejected_methods = set()
    for row in contract("openapi-v1"):
        method, path = row["method"], row["path"]
        result = send(app, method, path)
        if default and path.startswith(("/api/v1/playlists", "/api/v1/notifications", "/api/v1/webhooks")):
            assert result.response.status == 404 and result.journal_status == "not_started", (method, path)
            continue
        response = result.response
        if response.status == 404:
            assert result.journal_status == "not_started"
            unmapped.add((method, path))
        elif response.status == 200:
            assert json.loads(response.body) == {"code": 1, "message": "未知错误", "data": None}
            rejected_methods.add((method, path))
        else:
            expected = row["failure"]["response"]
            assert response.status == expected["status"] == 401, (method, path)
            assert json.loads(response.body) == expected["body"], (method, path)
    expected_unmapped = set()
    if default:
        expected_unmapped.add(("POST", "/api/v1/videos/{videoId}/upload-complete"))
        expected_unmapped.add(("POST", "/api/v1/videos/{videoId}/upload-credentials"))
        expected_unmapped.add(("DELETE", "/api/v1/comments/{commentId}"))
    assert unmapped == expected_unmapped
    expected_rejected = set()
    if default:
        expected_rejected.add(("POST", "/api/v1/videos"))
        expected_rejected.add(("DELETE", "/api/v1/videos/{videoId}"))
        expected_rejected.add(("PATCH", "/api/v1/videos/{videoId}"))
    assert rejected_methods == expected_rejected


def test_oauth_exchange_contract(backend):
    for row in contract("oauth"):
        case = row["failure"]
        result = send(backend, row["method"], row["path"], parameters=tuple(case["request"]["form"].items()))
        assert result.response.status == case["response"]["status"]
        assert json.loads(result.response.body) == case["response"]["body"]
        assert send(backend, "GET", row["path"]).response.status == 404


def test_developer_factory_contract():
    assert build_developer_application() is None
    missing = set()
    for row in contract("developer-account") + contract("legacy-app"):
        db = Database()
        app = build_developer_application(enabled=True, database_provider=lambda: db, jwt_secret="fixture",
                                          apps_enabled=True, app_tokens_enabled=True, webhook_post=Mock())
        if row["path"] == "/developer/register":
            seed(db["developer"])
        if row["path"] == "/developer/app/list":
            db["developerApp"].fail_reads = True
        response = call(app, row, "failure")
        if response.status == 404:
            missing.add((row["method"], row["path"]))
        else:
            expected = row["failure"]["response"]
            assert response.status == expected["status"], row["path"]
            assert json.loads(response.body) == expected["body"], row["path"]
    assert not missing


def test_default_runtime_is_narrower_than_opt_in_factory(default_app, backend):
    app = default_app
    defaults = {path for _, path in STATIC if path.startswith(("/playback/", "/watchHistory/"))}
    defaults.update({
        "/category/list", "/client/requestClientId", "/cover/youtubeUploadFinishCallback", "/exceptionLog/getById",
        "/heartbeat/add", "/progress/getProgress", "/search", "/session/requestSessionId",
        "/user/getChannel", "/user/getMyProfile", "/user/getUserById",
        "/user/getUserByToken", "/user/requestVerificationCode", "/user/submitVerificationCode", "/user/updateProfile",
        "/video/getPublicVideoList",
    })
    assert app.routing.methods == {path: backend.routing.methods[path] for path in defaults}
    assert app.routing.protected == backend.routing.protected & defaults
    for method, path in STATIC | SPECIAL | BILLS | AUTH:
        if path in defaults or path.startswith("/api/v1/"):
            continue
        blocked = {"/transcode/cloudFunctionCallback", "/video/rawFileUploadFinish"}
        assert send(app, method, path).response.status == (503 if path in blocked else 404), path
