import base64
import json
from datetime import UTC, datetime, timedelta
from http.client import RemoteDisconnected
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from test_paid_task_guard import Inbox

from video_serverless import backend_fc, backend_runtime
from video_serverless.adapters import cloud_submit
from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore
from video_serverless.business.cloud_task_submission import CPU
from video_serverless.business.paid_task_guard import DispatchResult, PaidState
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, YOUTUBE_COVER_CALLBACK_PATH
from video_serverless.comment_application import COMMENT_READ_METHODS
from video_serverless.ports.rate_limit import RateLimitDecision
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    return dict(BACKEND_READ_ONLY_PREVIEW="false",
                MONGODB_URI="mongodb://localhost", MONGODB_DATABASE="fixture", OSS_BUCKET="fixture",
                OSS_ENDPOINT="https://objects.invalid", OSS_ACCESS_KEY_ID="fixture", OSS_ACCESS_KEY_SECRET="fixture",
                CALLBACK_SECRET="fixture", PUBLIC_BASE_URL="https://backend.invalid",
                COVER_ACCESS_BASE_URL="https://covers.invalid", TRANSCODE_CPU_URL="https://cpu.invalid",
                TRANSCODE_GPU_URL="https://gpu.invalid", TRANSCODE_INVOKE_SECRET="fixture")


@pytest.fixture
def runtime(monkeypatch, config):
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    db = SimpleNamespace(with_options=lambda **options: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    # Exercise isolated worker composition and restarts with fixture stores only.
    from functools import partial

    ready = Mock(side_effect=AssertionError("unexpected ready effect"))
    monkeypatch.setattr(backend_runtime, "build_from_env", partial(backend_runtime._build_runtime, on_ready=ready))
    return backend_runtime.build_from_env(config)


def test_missing_configuration(config):
    del config["MONGODB_URI"]
    with pytest.raises(ValueError, match="MONGODB_URI"):
        backend_runtime.build_from_env(config)


def test_video_detail_flag_is_opt_in_and_read_only(runtime, config):
    from video_serverless.video_admin_application import DETAIL, INFO, RAW_DOWNLOAD, SETTINGS, DELETE

    assert DETAIL not in runtime.application.routing.methods
    config["ENABLE_VIDEO_DETAIL"] = "true"
    enabled = backend_runtime.build_from_env(config).application
    assert enabled.routing.methods.get(DETAIL) == "GET"
    assert enabled.routing.protected.isdisjoint({DETAIL, INFO, SETTINGS, DELETE, RAW_DOWNLOAD})
    assert not enabled.routing.methods.keys() & {INFO, SETTINGS, DELETE, RAW_DOWNLOAD}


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


def test_oauth_exchange_flag_is_opt_in(runtime, config):
    assert runtime.application.oauth_exchange is None
    config["ENABLE_OAUTH_EXCHANGE"] = "true"
    enabled = backend_runtime.build_from_env(config).application
    assert enabled.oauth_exchange.tokens is enabled.openapi_users.oauth


@pytest.mark.parametrize("enabled", [False, True])
def test_fc_restart_recovers_accepted_execution_timeout(runtime, config, monkeypatch, enabled):
    if enabled:
        config["ENABLE_CLOUD_TASK_TIMEOUT_RETRY"] = "true"
    else:
        config["ENABLE_PAID_TASK_GUARD"] = "true"
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 16, tzinfo=UTC)
    inbox = Inbox()
    send = Mock(side_effect=[(202, "first"), (202, "second")])
    failed = Mock()
    monkeypatch.setattr(backend_runtime, "datetime", clock)
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda db: inbox)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active", lambda self, video_id: True)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "failed", failed)
    monkeypatch.setattr(backend_runtime.FcHttpClient, "submit", send)
    monkeypatch.setattr(type(runtime.raw.queue.inbox), "due", Mock(return_value=[]))
    monkeypatch.setattr(type(runtime.delivery), "pending", Mock(return_value=[]))
    monkeypatch.setattr(type(runtime.application.cloud_callback.callbacks), "recover", Mock(return_value=0))

    initial = backend_runtime.build_from_env(config)
    first = initial.submissions.prepare(operation="PROBE", video_id="v", ref_id=None,
                                        source="source.mp4", directory="probe")
    initial.submissions.dispatch(row=first)
    task_id = first["_id"]
    accepted = inbox.get(task_id)
    lookup = Mock()
    restarted = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: restarted)
    event = {"action": "recover", "limit": 1}
    clock.now.return_value = accepted["deadline"] - timedelta(milliseconds=1)
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    clock.now.return_value = accepted["deadline"]
    assert backend_fc.handler(event, None)["cloudScanned"] == 1

    if enabled:
        saved = inbox.get(task_id)
        assert saved["status"] == "RETRY_WAIT" and saved["attemptCount"] == 2
        assert saved["attemptId"] != accepted["attemptId"] and saved["deadline"] > accepted["deadline"]
        send.assert_called_once()
        failed.assert_not_called()
        clock.now.return_value = saved["deadline"]
        restarted = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
        assert backend_fc.handler(event, None)["cloudScanned"] == 1
        retry = inbox.get(task_id)
        assert retry["status"] == "SUBMITTED" and retry["attemptId"] == saved["attemptId"]
        assert retry["payloadSnapshot"]["outputDir"] == "probe/attempts/" + saved["attemptId"]
        assert retry["fcRequestId"] == "second"
        assert backend_fc.handler(event, None)["cloudScanned"] == 0
        clock.now.return_value = retry["deadline"]
        assert backend_fc.handler(event, None)["cloudScanned"] == 1

    dead = inbox.get(task_id)
    assert dead["status"] == "DEAD" and dead["failureRecorded"] is True
    app = restarted.application.cloud_callback
    for attempt_id in {accepted["attemptId"], dead["attemptId"]}:
        assert app.callback(dict(taskId=task_id, attemptId=attempt_id, status="FAILED")) == 200
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    assert inbox.get(task_id) == dead and send.call_count == (2 if enabled else 1)
    failed.assert_called_once()
    lookup.assert_not_called()


@pytest.mark.parametrize("paid_guard", [False, True])
@pytest.mark.parametrize("task_events", [False, True])
def test_fc_restart_dispatches_saved_unsent_task_once(runtime, config, monkeypatch, paid_guard, task_events):
    if paid_guard:
        config["ENABLE_PAID_TASK_GUARD"] = "true"
    if task_events:
        config["ENABLE_TASK_EVENTS"] = "true"

    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 16, tzinfo=UTC)
    monkeypatch.setattr(backend_runtime, "datetime", clock)
    inbox = Inbox()
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda db: inbox)
    source = Mock(return_value=("source.mp4", "videos/u/202612/v"))
    send = Mock()
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "source", source)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active", lambda self, video_id: video_id == "v")
    monkeypatch.setattr(backend_runtime.FcHttpClient, "submit", send)

    initial = backend_runtime.build_from_env(config)
    assert (initial.submissions.guard is not None) == paid_guard
    assert (initial.application.task_events is not None) == task_events
    with monkeypatch.context() as interrupted:
        interrupted.setattr(inbox, "change", Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            initial.submissions.transcode(video_id="v")

    key = "fc-PROBE-v"
    saved = inbox.get(key)
    assert saved["status"] == "CREATED" and "fcRequestId" not in saved
    assert saved.get("paidState") == (PaidState.NOT_SENT if paid_guard else None)
    send.assert_not_called()

    clock.now.return_value = saved["deadline"] + timedelta(seconds=1)
    lookup = Mock()
    restarted = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
    assert restarted.submissions is not initial.submissions
    assert restarted.submissions.client is not initial.submissions.client
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: restarted)
    empty_cursor = MagicMock()
    empty_cursor.sort.return_value = empty_cursor
    empty_cursor.batch_size.return_value = empty_cursor
    monkeypatch.setattr(type(restarted.raw.queue.inbox), "due", Mock(return_value=empty_cursor))
    monkeypatch.setattr(type(restarted.delivery), "pending", Mock(return_value=empty_cursor))
    monkeypatch.setattr(type(restarted.application.cloud_callback.callbacks), "recover", lambda self, limit: 0)

    expected_payload = saved["payloadSnapshot"] | {
        "outputDir": f"{saved['outputBaseDir']}/attempts/{saved['attemptId']}",
    }
    expected_deadline = clock.now.return_value + timedelta(milliseconds=saved["executionTimeoutMs"])

    def accept(provider, payload):
        claimed = inbox.get(key)
        assert claimed["status"] == "SUBMITTED" and claimed["deadline"] == expected_deadline
        assert claimed.get("paidState") == (PaidState.SENDING if paid_guard else None)
        assert claimed["payloadSnapshot"] == payload == expected_payload
        return 202, "fixture-request"

    send.side_effect = accept
    event = {"action": "recover", "limit": 1}
    assert backend_fc.handler(event, None) == dict(rawRecovered=0, rawConsumed=0, cloudScanned=1, callbacksScanned=0)
    recovered = inbox.get(key)
    assert recovered["status"] == "SUBMITTED" and recovered["fcRequestId"] == "fixture-request"
    assert recovered["attemptId"] == saved["attemptId"] and recovered["attemptCount"] == saved["attemptCount"] == 1
    assert recovered.get("paidState") == (PaidState.ACCEPTED if paid_guard else None)
    assert backend_fc.handler(event, None) == dict(rawRecovered=0, rawConsumed=0, cloudScanned=0, callbacksScanned=0)
    assert inbox.rows == {key: recovered}
    source.assert_called_once_with("v")
    send.assert_called_once_with(CPU, expected_payload)
    lookup.assert_not_called()


@pytest.mark.parametrize("task_events", ["false", "true"])
def test_fc_restart_reconciles_paid_send_without_replaying(runtime, config, monkeypatch, task_events):
    assert runtime.submissions.guard is None
    config.update(ENABLE_PAID_TASK_GUARD="true", ENABLE_TASK_EVENTS=task_events)
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 16, tzinfo=UTC)
    monkeypatch.setattr(backend_runtime, "datetime", clock)
    inbox = Mock()
    row = {}

    def create(document):
        if not row:
            row.update(document)
        return dict(row)

    def change(observed, fields):
        assert observed == row
        row.update(fields)
        return dict(row)

    inbox.create.side_effect = create
    inbox.get.side_effect = lambda key: dict(row) if key == row.get("_id") else None
    inbox.change.side_effect = change
    inbox.due.side_effect = lambda now, limit: [dict(row)] if row["deadline"] <= now else []
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda db: inbox)
    send = Mock(side_effect=SystemExit)
    monkeypatch.setattr(backend_runtime.FcHttpClient, "submit", send)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active", lambda self, video_id: True)
    first = backend_runtime.build_from_env(config)
    tasks = first.raw.worker.tasks
    assert tasks.guard is not None and tasks.guard.lookup is None
    prepared = tasks.prepare("PROBE", "v", None, "source.mp4", "probe")
    with pytest.raises(SystemExit):
        tasks.dispatch(prepared)
    assert row["paidState"] == PaidState.SENDING

    lookup = Mock(return_value=True)
    restarted = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
    assert restarted.submissions is restarted.application.cloud_callback.submissions is restarted.raw.worker.tasks
    assert restarted.submissions is not tasks
    if restarted.application.task_events is not None:
        assert restarted.application.task_events.queue.worker.tasks is restarted.submissions

    monkeypatch.setattr(backend_fc, "get_runtime", lambda: restarted)
    raw_results = {"recovered": 0, "processed": 0}
    monkeypatch.setattr(type(restarted.application), "handle_event", lambda self, event: raw_results)
    monkeypatch.setattr(type(restarted.raw.queue), "recover", lambda self, limit: 0)
    monkeypatch.setattr(type(restarted.delivery), "pending", lambda self, now, limit: [])
    monkeypatch.setattr(type(restarted.application.cloud_callback.callbacks), "recover", lambda self, limit: 0)
    replayed = restarted.submissions.prepare("PROBE", "v", None, "source.mp4", "probe")
    assert restarted.submissions.dispatch(replayed) == DispatchResult.IN_PROGRESS
    for state in (PaidState.UNKNOWN, PaidState.ACCEPTED):
        clock.now.return_value = row["deadline"]
        result = backend_fc.handler({"action": "recover"}, None)
        assert result == dict(rawRecovered=0, rawConsumed=0, cloudScanned=1, callbacksScanned=0)
        assert (row["paidState"], row["attemptId"], row["attemptCount"]) == (state, prepared["attemptId"], 1)
        if state == PaidState.UNKNOWN:
            lookup.assert_not_called()
    lookup.assert_called_once_with(CPU, prepared["_id"], prepared["attemptId"])
    assert inbox.due.call_count == 2
    send.assert_called_once()


@pytest.mark.parametrize("interruption", [RemoteDisconnected, SystemExit])
def test_fc_restart_checks_sent_but_unaccepted_task_without_resending(runtime, config, monkeypatch, interruption):
    assert runtime.submissions.guard is None
    config["ENABLE_PAID_TASK_GUARD"] = "true"
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 16, tzinfo=UTC)
    monkeypatch.setattr(backend_runtime, "datetime", clock)
    inbox = Inbox()
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda db: inbox)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active", lambda self, video_id: video_id == "v")
    failed = Mock()
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "failed", failed)

    connection = Mock()
    connect = Mock(return_value=connection)
    monkeypatch.setattr(cloud_submit, "HTTPSConnection", connect)
    initial = backend_runtime.build_from_env(config)
    saved = initial.submissions.prepare(operation="PROBE", video_id="v", ref_id=None,
                                        source="source.mp4", directory="probe")
    key = saved["_id"]

    def interrupt_after_send():
        connection.request.assert_called_once()
        sending = inbox.get(key)
        assert (sending["status"], sending["paidState"]) == ("SUBMITTED", PaidState.SENDING)
        raise interruption()

    connection.getresponse.side_effect = interrupt_after_send
    if interruption is SystemExit:
        with pytest.raises(SystemExit):
            initial.submissions.dispatch(row=saved)
        assert inbox.get(key)["paidState"] == PaidState.SENDING
    else:
        assert initial.submissions.dispatch(row=saved) == PaidState.UNKNOWN

    sent = inbox.get(key)
    method, path, body, headers = connection.request.call_args.args
    assert (method, path, headers["X-Fc-Invocation-Type"]) == ("POST", "/", "Async")
    assert json.loads(body) == sent["payloadSnapshot"]
    assert sent["fcRequestId"] is None

    lookup = Mock(side_effect=[False, None, False])
    restarted = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
    assert restarted.submissions is not initial.submissions
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: restarted)
    monkeypatch.setattr(type(restarted.raw.queue.inbox), "due", Mock(return_value=[]))
    monkeypatch.setattr(type(restarted.delivery), "pending", Mock(return_value=[]))
    monkeypatch.setattr(type(restarted.application.cloud_callback.callbacks), "recover", Mock(return_value=0))
    event = {"action": "recover", "limit": 1}
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    lookup.assert_not_called()
    if interruption is SystemExit:
        clock.now.return_value = sent["deadline"]
        assert backend_fc.handler(event, None)["cloudScanned"] == 1
        assert inbox.get(key)["paidState"] == PaidState.UNKNOWN
        lookup.assert_not_called()

    assert restarted.submissions.dispatch(row=inbox.get(key)) == DispatchResult.IN_PROGRESS
    for checks in (1, 1):
        clock.now.return_value = inbox.get(key)["deadline"]
        assert backend_fc.handler(event, None)["cloudScanned"] == 1
        waiting = inbox.get(key)
        assert (waiting["status"], waiting["paidState"], waiting["paidChecks"]) == (
            "SUBMITTED", PaidState.UNKNOWN, checks,
        )
        assert waiting["deadline"] > clock.now.return_value
        assert backend_fc.handler(event, None)["cloudScanned"] == 0

    clock.now.return_value = inbox.get(key)["deadline"]
    assert backend_fc.handler(event, None)["cloudScanned"] == 1
    dead = inbox.get(key)
    assert (dead["status"], dead["paidState"], dead["paidChecks"]) == ("DEAD", PaidState.FAILED, 2)
    assert dead["deadLetter"]["attemptId"] == dead["attemptId"] == saved["attemptId"]
    assert dead["attemptCount"] == saved["attemptCount"] == 1
    assert dead["fcRequestId"] is None and dead["payloadSnapshot"] == sent["payloadSnapshot"]
    assert dead["failureRecorded"] is False
    failed.assert_not_called()
    assert backend_fc.handler(event, None)["cloudScanned"] == 1
    assert inbox.get(key) == dead | {"failureRecorded": True}
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    failed.assert_called_once_with(dead)
    assert [call.args for call in lookup.call_args_list] == [(CPU, key, saved["attemptId"])] * 3
    connect.assert_called_once()
    connection.request.assert_called_once()
    connection.close.assert_called_once()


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
