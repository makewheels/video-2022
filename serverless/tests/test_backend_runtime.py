import base64
import json
from types import SimpleNamespace

import pytest

from video_serverless import backend_fc, backend_runtime
from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, YOUTUBE_COVER_CALLBACK_PATH
from video_serverless.comment_application import COMMENT_READ_METHODS
from video_serverless.ports.rate_limit import RateLimitDecision
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH


@pytest.fixture
def config():
    return dict(MONGODB_URI="mongodb://localhost", MONGODB_DATABASE="fixture", OSS_BUCKET="fixture",
                OSS_ENDPOINT="https://objects.invalid", OSS_ACCESS_KEY_ID="fixture", OSS_ACCESS_KEY_SECRET="fixture",
                CALLBACK_SECRET="fixture", PUBLIC_BASE_URL="https://backend.invalid",
                COVER_ACCESS_BASE_URL="https://covers.invalid", FC_CPU_URL="https://cpu.invalid",
                FC_GPU_URL="https://gpu.invalid", FC_INVOKE_SECRET="fixture")


@pytest.fixture
def runtime(monkeypatch, config):
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    db = SimpleNamespace(with_options=lambda **options: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    return backend_runtime.build_from_env(config)


def test_missing_configuration(config):
    del config["MONGODB_URI"]
    with pytest.raises(ValueError, match="MONGODB_URI"):
        backend_runtime.build_from_env(config)


def test_routes_and_domain_wiring(runtime, config):
    app = runtime.application
    assert app.routing.methods[RAW_COMPLETION_PATH] == "GET"
    assert app.routing.methods[CALLBACK_PATH] == "POST"
    assert app.routing.methods[YOUTUBE_COVER_CALLBACK_PATH] == "GET"
    assert not COMMENT_READ_METHODS.keys() & app.routing.methods.keys()
    assert runtime.raw.worker.tasks is runtime.submissions is app.cloud_callback.submissions
    assert app.cloud_callback.callbacks.objects is runtime.local_scan.registration.objects
    config["ENABLE_PUBLIC_COMMENT_READS"] = "true"
    enabled = backend_runtime.build_from_env(config)
    assert enabled.application.routing.methods == {**app.routing.methods, **COMMENT_READ_METHODS}


def test_fc_openapi_docs_are_opt_in(runtime, config, monkeypatch):
    path = "/api/v1/openapi"
    event = {"requestContext": {"http": {"path": path, "method": "GET"}}}
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    assert backend_fc.handler(event, None)["statusCode"] == 404

    config["ENABLE_OPENAPI_DOCS"] = "true"
    enabled = backend_runtime.build_from_env(config)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: enabled)
    response = backend_fc.handler(event, None)
    assert response["statusCode"] == 200
    assert json.loads(response["body"])["info"]["version"] == "v1"


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_fc_v1_rate_limit_is_opt_in(runtime, config, monkeypatch, method):
    def consume(self, key, application):
        assert (key, application) == ("192.0.2.1", False)
        return RateLimitDecision(
            minute_limit=30, day_limit=5000, minute_remaining=0, day_remaining=4999, reset=1700000060, retry_after=2,
        )

    monkeypatch.setattr(MongoRateLimitStore, "consume", consume)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    event = {"requestContext": {"http": {"path": "/api/v1/missing", "method": method, "sourceIp": "192.0.2.1"}}}
    disabled = backend_fc.handler(event, None)
    assert disabled["statusCode"] == 404
    assert "X-RateLimit-Limit" not in disabled["headers"]

    config["ENABLE_OPENAPI_RATE_LIMIT"] = "true"
    enabled = backend_runtime.build_from_env(config)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: enabled)
    response = backend_fc.handler(event, None)
    assert response["statusCode"] == 429
    assert response["headers"]["Retry-After"] == "2"
    assert response["headers"]["X-RateLimit-Daily-Remaining"] == "4999"
    if method == "HEAD":
        assert response["body"] == ""
    else:
        assert json.loads(response["body"]) == {
            "error": "rate_limit_exceeded", "message": "请求频率超限", "retryAfter": 2,
        }


@pytest.mark.parametrize("event", [{"httpMethod": "POST", "path": CALLBACK_PATH},
                                   {"requestContext": {"http": {"path": CALLBACK_PATH, "method": "POST"}}}])
def test_callback_http(runtime, monkeypatch, event):
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    received = []
    def callback(self, payload):
        received.append(payload)
        return 200
    monkeypatch.setattr(type(runtime.application.cloud_callback), "callback", callback)
    event = dict(event, isBase64Encoded=True, body=base64.b64encode(b'{"taskId":"sample"}').decode(),
                 action="recover")
    assert backend_fc.handler(event, None)["statusCode"] == 403
    event["headers"] = {"x-callback-secret": "fixture"}
    assert backend_fc.handler(json.dumps(event).encode(), None)["statusCode"] == 200
    assert received == [{"taskId": "sample"}]


def test_youtube_cover_callback_http(runtime, monkeypatch):
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    completion = runtime.application.cloud_callback.youtube_covers
    finished = []

    def finish(self, cover_id):
        finished.append(cover_id)
        return 0

    monkeypatch.setattr(type(completion), "finish", finish)
    event = {"httpMethod": "GET", "path": YOUTUBE_COVER_CALLBACK_PATH,
             "rawQueryString": "coverId=c_cover&token=fixture"}
    assert backend_fc.handler(event, None)["statusCode"] == 403
    event["headers"] = {"x-callback-secret": "fixture"}
    response = backend_fc.handler(event, None)
    assert response["statusCode"] == 200 and json.loads(response["body"])["code"] == 0
    assert finished == ["c_cover"]


@pytest.mark.parametrize("event", [{"action": "recover", "limit": 4},
                                   {"triggerName": "timer", "triggerTime": "now", "payload": '{"limit":4}'}])
def test_timer_counts(runtime, monkeypatch, event):
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    for service in (runtime.raw.queue, runtime.submissions, runtime.application.cloud_callback.callbacks):
        monkeypatch.setattr(type(service), "recover", lambda self, limit: limit)
    monkeypatch.setattr(type(runtime.delivery), "pending", lambda self, now, limit: [])
    assert backend_fc.handler(event, None) == dict(rawRecovered=4, rawConsumed=0, cloudScanned=4, callbacksScanned=4)


def test_private_local_scan_and_consume(runtime, monkeypatch):
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    monkeypatch.setattr(type(runtime.local_scan), "scan", lambda self, video, file: [video, file])
    monkeypatch.setattr(type(runtime.raw), "consume", lambda self, *identity: identity == ("t", "a", 2))
    assert backend_fc.handler({"action": "local-scan", "videoId": "v", "fileId": "f"}, None) == ["v", "f"]
    assert backend_fc.handler({"action": "consume", "taskId": "t", "attemptId": "a", "deliveryCount": 2},
                              None) == {"consumed": True}


def test_callback_selects_task_store(runtime, monkeypatch):
    callbacks = runtime.application.cloud_callback
    row = {"_id": "p", "videoId": "v", "operation": "PROBE", "attemptId": "a", "status": "SUBMITTED",
           "payloadSnapshot": {"outputDir": "out"}}
    monkeypatch.setattr(type(runtime.submissions.inbox), "get", lambda self, key: row if key == "p" else None)
    monkeypatch.setattr(type(runtime.submissions.media), "active", lambda self, video_id: video_id == "v")
    monkeypatch.setattr(type(callbacks.callbacks), "handle", lambda self, body: 404)
    body = {"taskId": "p", "attemptId": "a", "status": "SUCCEEDED", "outputManifestKey": "other/result.json"}
    assert callbacks.callback(body) == 400
    assert callbacks.callback(body | {"attemptId": "old"}) == 200
    assert callbacks.callback(body | {"taskId": "legacy"}) == 404


def test_runtime_cache_initializes_once(monkeypatch, runtime):
    from concurrent.futures import ThreadPoolExecutor

    calls = []
    def build(env):
        calls.append(True)
        return runtime
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    monkeypatch.setattr(backend_runtime, "build_from_env", build)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(result is runtime for result in pool.map(lambda _: backend_runtime.get_runtime(), range(16)))
    assert calls == [True]


def test_http_query_and_address(runtime, monkeypatch):
    from video_serverless.http import Response
    from video_serverless.request_cycle import CycleResult

    captured = []
    def dispatch(self, metadata, body):
        captured.append(metadata)
        return CycleResult(Response.text("ok"), "skipped")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    monkeypatch.setattr(type(runtime.application), "dispatch", dispatch)
    event = {"requestContext": {"http": {"sourceIp": "192.0.2.1", "path": "/search", "method": "GET"}},
             "rawQueryString": "q=a%2Bb&q=&page=2", "headers": {"X-Test": "sample"}}
    assert backend_fc.handler(event, None)["body"] == "ok"
    request, = captured
    assert request.parameters == (("q", "a+b"), ("q", ""), ("page", "2"))
    assert request.remote_addr == "192.0.2.1"
    assert request.first_header("x-test") == "sample"
