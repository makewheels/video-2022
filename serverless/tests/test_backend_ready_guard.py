from unittest.mock import Mock

import pytest
from test_backend_runtime import config as config
from test_backend_runtime import runtime as runtime

from video_serverless import backend_fc, backend_runtime
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, YOUTUBE_COVER_CALLBACK_PATH
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH


@pytest.fixture
def guarded(config, monkeypatch):
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    database = Mock()
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", database)
    runtime = backend_runtime.build_from_env(config)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    monkeypatch.delenv("BACKEND_HTTP_ONLY", raising=False)
    yield runtime
    database.assert_not_called()


def test_no_workers(guarded):
    assert guarded.raw is guarded.local_scan is guarded.submissions is guarded.delivery is None
    assert guarded.application.task_events is guarded.application.task_deadlines is None
    with pytest.raises(ValueError, match="disabled"):
        guarded.recover()
    with pytest.raises(ValueError, match="disabled"):
        guarded.consume_pending(1)


@pytest.mark.parametrize("event", [{"action": "recover"}, {"triggerName": "timer"},
                                   {"action": "local-scan", "videoId": "legacy"},
                                   {"action": "consume", "taskId": "legacy", "attemptId": "a", "deliveryCount": 1},
                                   {"action": "recover", "taskIds": ["legacy"]}])
def test_private_tasks_blocked_before_lookup(guarded, event):
    with pytest.raises(ValueError, match="disabled"):
        backend_fc.handler(event, None)


@pytest.mark.parametrize("method,path", [("GET", RAW_COMPLETION_PATH), ("POST", CALLBACK_PATH)])
def test_no_http_task_writes_even_with_secret(guarded, method, path):
    methods = guarded.application.routing.methods
    assert path not in methods
    assert methods[YOUTUBE_COVER_CALLBACK_PATH] == "GET"
    event = {"rawPath": path, "httpMethod": method, "headers": {"x-callback-secret": "fixture"},
             "body": '{"taskId":"legacy","attemptId":"a","status":"SUCCEEDED"}'}
    assert backend_fc.handler(event, None)["statusCode"] == 503


@pytest.mark.parametrize("flag", ["VIDEO_READY", "TASK_EVENTS", "TASK_DEADLINES", "PAID_TASK_GUARD",
                                  "CLOUD_TASK_TIMEOUT_RETRY", "YOUTUBE_RAW_HANDOFF"])
def test_cannot_enable_unisolated_tasks(config, monkeypatch, flag):
    monkeypatch.setattr(backend_runtime, "_bucket", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError, match="isolated"):
        backend_runtime.build_from_env(config | {"ENABLE_" + flag: "true"})


def test_cover_only_callback_cannot_replay_tasks(guarded):
    callback = guarded.application.cloud_callback
    assert callback.youtube_covers is not None
    with pytest.raises(ValueError, match="disabled"):
        callback.callback({"taskId": "legacy"})
    with pytest.raises(ValueError, match="disabled"):
        callback.recover()
    event = {"rawPath": YOUTUBE_COVER_CALLBACK_PATH, "rawQueryString": "coverId=legacy"}
    assert backend_fc.handler(event, None)["statusCode"] == 403


def test_isolated_worker_composition_shares_one_handler(runtime):
    handler = runtime.local_scan.on_ready
    assert runtime.raw.worker.tasks.video_ready is handler
    assert runtime.application.cloud_callback.callbacks.on_ready is handler
