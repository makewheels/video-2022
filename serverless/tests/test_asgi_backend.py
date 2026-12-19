"""ASGI server shell and playback runtime wiring for the new-domain deployment."""

import pytest
from starlette.testclient import TestClient

import video_serverless.asgi_backend as asgi
from video_serverless import backend_fc, backend_runtime, backend_scf
from video_serverless.backend_runtime import _playback_env
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult


class StubApplication:
    def __init__(self):
        self.seen = []

    def dispatch(self, request, body):
        self.seen.append((request, body))
        return CycleResult(
            Response(201, b'{"ok":true}', {"Content-Type": "application/json", "X-Test": "1"}), "skipped")


class StubRuntime:
    def __init__(self):
        self.application = StubApplication()


def test_asgi_shell_forwards_legacy_request_and_response(monkeypatch):
    runtime = StubRuntime()
    monkeypatch.setattr(asgi, "get_runtime", lambda: runtime)
    with TestClient(asgi.app, base_url="https://v2.oneclick.video") as client:
        response = client.post("/video/getPublicVideoList?a=1&a=2", content=b'{"x":1}',
                               headers={"Token": "t", "Content-Type": "application/json"})
    assert response.status_code == 201
    assert response.content == b'{"ok":true}'
    assert response.headers["x-test"] == "1"
    request, body = runtime.application.seen[0]
    assert (request.method, request.path, body) == ("POST", "/video/getPublicVideoList", b'{"x":1}')
    assert request.parameters == (("a", "1"), ("a", "2"))
    assert request.first_header("token") == "t"
    assert request.url == "https://v2.oneclick.video/video/getPublicVideoList"


def test_healthz_does_not_build_the_runtime(monkeypatch):
    def explode():
        raise AssertionError("runtime must stay lazy")

    monkeypatch.setattr(asgi, "get_runtime", explode)
    with TestClient(asgi.app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(("env", "message"), [
    ({"PLAYBACK_SIGNATURE_SECRET": "s"}, "together"),
    ({"INTERNAL_BASE_URL": "https://v2.example"}, "together"),
    ({"PLAYBACK_SIGNATURE_SECRET": "s", "INTERNAL_BASE_URL": "http://v2.example"}, "HTTPS"),
    ({"PLAYBACK_SIGNATURE_SECRET": "s", "INTERNAL_BASE_URL": "https://user:pass@v2.example"}, "HTTPS"),
])
def test_playback_env_rejects_partial_or_insecure(env, message):
    with pytest.raises(ValueError, match=message):
        _playback_env(env)


def test_signed_urls_keep_literal_slashes_and_https():
    from video_serverless.backend_runtime import SignedUrls

    class Bucket:
        def sign_url(self, method, key, seconds, slash_safe=False):
            assert (method, seconds, slash_safe) == ("GET", 60, True)
            return "http://bucket.example/" + key

    assert SignedUrls(Bucket()).sign("videos/a/b.ts", 60) == "https://bucket.example/videos/a/b.ts"


def test_playback_env_accepts_complete_pair():
    assert _playback_env({"PLAYBACK_SIGNATURE_SECRET": " s ", "INTERNAL_BASE_URL": " https://v2.oneclick.video "}) == (
        "s", "https://v2.oneclick.video")


def runtime_env():
    return {
        "MONGODB_URI": "mongodb://127.0.0.1:27017", "MONGODB_DATABASE": "video-asgi-test",
        "OSS_BUCKET": "video-2022-dev", "OSS_ENDPOINT": "oss-cn-beijing.aliyuncs.com",
        "OSS_ACCESS_KEY_ID": "fixture", "OSS_ACCESS_KEY_SECRET": "fixture",
        "CALLBACK_SECRET": "fixture", "PUBLIC_BASE_URL": "https://v2.oneclick.video",
        "COVER_ACCESS_BASE_URL": "https://v2.oneclick.video",
        "TRANSCODE_CPU_URL": "https://cpu.example.invalid", "TRANSCODE_GPU_URL": "https://gpu.example.invalid",
        "TRANSCODE_INVOKE_SECRET": "fixture",
        "PLAYBACK_SIGNATURE_SECRET": "fixture", "INTERNAL_BASE_URL": "https://v2.oneclick.video",
    }


@pytest.mark.parametrize("entry", [asgi, backend_scf])
@pytest.mark.parametrize("fc_first", [True, False])
def test_runtime_from_env_installs_watch_and_file_routes(monkeypatch, entry, fc_first):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    env = runtime_env()
    monkeypatch.setattr(backend_runtime, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: MagicMock())
    monkeypatch.setattr(backend_runtime, "_bucket", lambda config: MagicMock())

    with pytest.raises(ValueError, match="Missing preview configuration"):
        backend_fc.get_runtime()
    env.update(V2_PREVIEW_MONGODB_URI="mongodb://localhost", V2_PREVIEW_MONGODB_DATABASE="preview",
               V2_PREVIEW_COVER_BASE_URL="https://covers.invalid")

    first = backend_fc.get_runtime() if fc_first else None
    runtime = entry.get_runtime()
    preview = backend_fc.get_runtime()
    assert isinstance(preview.application, backend_runtime.PreviewApplication)
    if fc_first:
        assert preview is first
    assert entry.get_runtime() is runtime
    env["BACKEND_READ_ONLY_PREVIEW"] = "true"
    assert isinstance(entry.get_runtime().application, backend_runtime.PreviewApplication)
    env["BACKEND_READ_ONLY_PREVIEW"] = "invalid"
    with pytest.raises(ValueError, match="BACKEND_READ_ONLY_PREVIEW"):
        entry.get_runtime()

    methods = runtime.application.routing.methods
    assert runtime.application.watch is not None
    assert "/watchController/getWatchInfo" in methods
    assert "/watchController/getMultivariantPlaylist.m3u8" in methods
    assert "/watchController/getM3u8Content.m3u8" in methods
    assert runtime.application.file_access is not None
    assert runtime.application.upload is None
