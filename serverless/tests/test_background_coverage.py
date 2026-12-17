"""Private FC task wakeups must never widen to a global recovery scan."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_access_fee_outbox import access as access
from test_oss_daily_collection import build, install
from test_task_events import EMPTY
from test_task_events import worker as worker

from video_serverless import backend_fc


@pytest.mark.parametrize("event", [
    {"action": "recover", "taskId": "raw-completion-a"},
    {"action": "recover", "taskIds": []},
    {"triggerName": "timer", "payload": '{"taskIds":["raw-completion-a"]}'},
])
def test_disabled_targeted_recovery_cannot_run_global_scanners(monkeypatch, event):
    runtime = install(monkeypatch, build())
    with pytest.raises(ValueError, match="Task events are disabled"):
        backend_fc.handler(event, None)
    runtime.recover.assert_not_called()


@pytest.fixture
def targeted(monkeypatch, worker):
    app = build(raw_completion_queue=worker.queue, task_events=True,
                task_event_worker=SimpleNamespace(process=worker.process))
    runtime = install(monkeypatch, app)
    for video_id in ("a", "b"):
        worker.queue.submit(video_id)
    return runtime


@pytest.mark.parametrize("event", [
    {"taskId": "raw-completion-a", "triggerTime": "now"},
    {"action": "recover", "taskIds": ["raw-completion-a"], "triggerName": "timer"},
    {"triggerName": "timer", "payload": {"taskId": "raw-completion-a"}},
    {"action": "consume", "taskId": "raw-completion-a"},
])
def test_replayed_wakeup_only_consumes_selected_work(targeted, worker, event):
    assert backend_fc.handler(event, None) == EMPTY | {"processed": 1}
    assert backend_fc.handler(event, None) == EMPTY | {"skipped": 1}
    worker.process.assert_called_once_with("a")
    assert worker.inbox.rows["raw-completion-b"]["status"] == "SUBMITTED"
    targeted.recover.assert_not_called()


def test_private_fee_replay_leaves_raw_work_pending(targeted, worker, access):
    targeted.application = replace(targeted.application, access_fee_outbox=access.app.access_fee_outbox)
    assert access.request().status == 302
    event = {"action": "access-fee-recover", "triggerName": "timer", "limit": 1}
    assert backend_fc.handler(event, None) == {"done": 1, "pending": 0, "failed": 0}
    assert access.access_id in access.fee.rows
    worker.process.assert_not_called()
    targeted.recover.assert_not_called()


@pytest.mark.parametrize("action", [
    "task-accepted", "recover", "consume", "requeue", "local-scan", "access-fee-recover",
])
def test_http_cannot_invoke_private_work(targeted, worker, action):
    private = {"action": action, "taskId": "raw-completion-a", "triggerName": "timer"}
    request = dict(private, httpMethod="POST", path="/internal", body=json.dumps(private))
    assert backend_fc.handler(request, None)["statusCode"] == 404
    worker.process.assert_not_called()
    targeted.recover.assert_not_called()
