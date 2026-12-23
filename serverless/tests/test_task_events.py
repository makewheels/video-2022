from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import Mock, call
from zoneinfo import ZoneInfo

import pytest
from test_backend_runtime import config as config
from test_backend_runtime import runtime as runtime
from test_task_recovery import NOW, MemoryInbox

from video_serverless import backend_fc, backend_runtime
from video_serverless.adapters.fc_task_events import MongoEventInbox
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.task_events import TaskEvents
from video_serverless.business.task_recovery import RawTaskQueue
from video_serverless.recovery_application import RecoveryApplication

EMPTY = {"processed": 0, "recovered": 0, "skipped": 0}


class EventInbox(MemoryInbox):
    def send(self, task_id, attempt_id, delivery_count):
        pass

    def pending(self, now, batch_size):
        assert batch_size >= 1
        return [row.copy() for row in self.rows.values()
                if row["status"] == "SUBMITTED" and row["deliveryConfirmed"] and row["deadline"] > now]

    def due(self, now, batch_size):
        assert batch_size >= 1
        return super().due(now, len(self.rows))


@pytest.fixture
def worker():
    inbox = EventInbox()
    clock = Mock(return_value=NOW)
    queue = RawTaskQueue(inbox, inbox, clock)
    process = Mock()
    audit = Mock()

    def restart(*, raw_queue=queue):
        return TaskEvents(RecoveryApplication(raw_queue, SimpleNamespace(process=process)), inbox, inbox, clock, audit)

    return SimpleNamespace(inbox=inbox, queue=queue, process=process, audit=audit, restart=restart)


def test_event_consumes_every_id_from_persisted_payload(worker):
    for video_id in ("a", "b", "c"):
        worker.queue.submit(video_id)
    event = {"taskId": "raw-completion-a", "taskIds": ["raw-completion-a", "raw-completion-b", "raw-completion-c"],
             "limit": 1}
    assert worker.restart().handle_event(event) == EMPTY | {"processed": 3}
    assert worker.process.call_args_list == [call("a"), call("b"), call("c")]
    assert {row["status"] for row in worker.inbox.rows.values()} == {"SUCCEEDED"}


@pytest.mark.parametrize(("status", "event_fields", "reason"), [
    (None, {}, "missing-task"),
    ("CREATED", {}, "not-consumable"),
    ("PROCESSING", {}, "already-claimed"),
    ("SUBMITTED", {"attemptId": "another-attempt"}, "stale-delivery"),
    ("SUBMITTED", {"deliveryCount": 0}, "stale-delivery"),
])
def test_skip_without_confirmation_or_state_change(worker, status, event_fields, reason):
    task_id = "raw-completion-a"
    if status:
        worker.queue.submit("a")
        worker.inbox.rows[task_id]["status"] = status
    before = worker.inbox.get(task_id)
    assert worker.restart().handle_event({"taskId": task_id, **event_fields}) == EMPTY | {"skipped": 1}
    assert worker.inbox.get(task_id) == before
    worker.process.assert_not_called()
    worker.audit.assert_called_once_with(task_id, reason)


def test_duplicate_wakeup_passes_once_through_business_worker(worker):
    worker.queue.submit("a")
    event = {"action": "task-accepted", "taskId": "raw-completion-a"}
    assert worker.restart().handle_event(event) == EMPTY | {"processed": 1}
    completed = worker.inbox.get(event["taskId"])
    assert worker.restart().handle_event(event) == EMPTY | {"skipped": 1}
    assert worker.inbox.get(event["taskId"]) == completed
    worker.process.assert_called_once_with("a")


def test_restart_replays_mailbox_confirmation_before_submitter_write(worker, monkeypatch):
    change = worker.inbox.change

    def confirm(task_id, attempt_id, delivery_count):
        row = worker.inbox.get(task_id)
        assert (row["attemptId"], row["deliveryCount"], row["status"]) == (
            attempt_id, delivery_count, "SUBMITTED",
        )
        # MongoRawDelivery durably confirms the mailbox before returning from send.
        assert change(row, {"deliveryConfirmed": True})

    def interrupt_before_write(row, fields):
        if fields == {"deliveryConfirmed": True}:
            raise SystemExit
        return change(row, fields)

    delivery = Mock(send=Mock(side_effect=confirm))
    queue = replace(worker.queue, delivery=delivery)
    with monkeypatch.context() as patch:
        patch.setattr(worker.inbox, "change", interrupt_before_write)
        with pytest.raises(SystemExit):
            queue.submit(video_id="a")

    task_id = "raw-completion-a"
    pending = worker.inbox.get(task_id)
    assert pending["status"] == "SUBMITTED" and pending["deliveryConfirmed"] is True
    assert pending["deliveryCount"] == 1 and pending["attemptCount"] == 1
    restarted_queue = replace(queue)
    restarted = worker.restart(raw_queue=restarted_queue)
    assert restarted.handle_event({"action": "timer"}) == EMPTY | {"processed": 1}
    completed = worker.inbox.get(task_id)
    assert completed == pending | {"status": "SUCCEEDED", "finishTime": NOW}
    assert restarted.handle_event({"taskId": task_id, "attemptId": task_id, "deliveryCount": 1}) == EMPTY | {
        "skipped": 1,
    }
    assert restarted.handle_event({"action": "timer"}) == EMPTY
    restarted_queue.submit(video_id="a")
    assert worker.inbox.get(task_id) == completed
    worker.process.assert_called_once_with("a")
    delivery.send.assert_called_once_with(task_id, task_id, 1)


def test_event_does_not_claim_replaced_lease_after_preflight(worker, monkeypatch):
    task_id = "raw-completion-a"
    worker.queue.submit("a")
    observed = worker.inbox.get(task_id)
    renewed = observed | {"deadline": observed["deadline"] + timedelta(seconds=1)}
    get = worker.inbox.get

    def reads():
        yield observed
        worker.inbox.rows[task_id] = renewed.copy()
        yield get(task_id)

    event = {"taskId": task_id}
    with monkeypatch.context() as patch:
        patch.setattr(worker.inbox, "get", Mock(side_effect=reads()))
        assert worker.restart().handle_event(event) == EMPTY | {"skipped": 1}
    assert get(task_id) == renewed
    worker.process.assert_not_called()
    worker.audit.assert_called_once_with(task_id, "lost-consume-claim")
    assert worker.restart().handle_event(event) == EMPTY | {"processed": 1}
    worker.process.assert_called_once_with("a")


def test_concurrent_wakeups_claim_same_lease_once(worker, monkeypatch):
    task_id = "raw-completion-a"
    worker.queue.submit("a")
    both_ready = Barrier(2, timeout=5)
    lock = Lock()
    change = worker.inbox.change

    def concurrent_change(row, fields):
        if fields["status"] == "PROCESSING":
            both_ready.wait()
        with lock:
            return change(row, fields)

    monkeypatch.setattr(worker.inbox, "change", concurrent_change)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(worker.restart().handle_event, {"taskId": task_id}) for _ in range(2)]
        results = [invocation.result() for invocation in calls]

    assert sorted(results, key=lambda result: result["processed"]) == [
        EMPTY | {"skipped": 1}, EMPTY | {"processed": 1},
    ]
    row = worker.inbox.get(task_id)
    assert (row["status"], row["attemptCount"], row["deliveryCount"]) == ("SUCCEEDED", 1, 1)
    worker.process.assert_called_once_with("a")
    worker.audit.assert_called_once_with(task_id, "lost-consume-claim")


def test_old_delivery_before_and_after_new_delivery_is_ignored(worker):
    task_id = "raw-completion-a"
    worker.queue.submit("a")
    first = {"taskId": task_id, "attemptId": task_id, "deliveryCount": 1}
    worker.queue.clock.return_value += worker.queue.lease
    assert worker.queue.recover() == 1
    second = first | {"deliveryCount": 2}
    events = worker.restart()

    pending = worker.inbox.get(task_id)
    assert events.handle_event(first) == EMPTY | {"skipped": 1}
    assert worker.inbox.get(task_id) == pending
    assert events.handle_event(second) == EMPTY | {"processed": 1}
    completed = worker.inbox.get(task_id)
    assert events.handle_event(first) == EMPTY | {"skipped": 1}
    assert events.handle_event(second) == EMPTY | {"skipped": 1}
    assert worker.inbox.get(task_id) == completed
    assert (completed["status"], completed["attemptId"], completed["attemptCount"], completed["deliveryCount"]) == (
        "SUCCEEDED", task_id, 1, 2,
    )
    worker.process.assert_called_once_with("a")


def test_worker_finishing_after_lease_recovery_cannot_overwrite_dead_letter(worker):
    task_id = "raw-completion-a"
    worker.queue.submit("a")

    def recover_during_processing(video_id):
        worker.queue.clock.return_value += worker.queue.lease
        assert worker.restart().handle_event({"action": "timer"}) == EMPTY | {"recovered": 1}

    worker.process.side_effect = recover_during_processing
    assert worker.restart().handle_event({"taskId": task_id}) == EMPTY | {"skipped": 1}
    row = worker.inbox.get(task_id)
    assert (row["status"], row["errorMessage"], row["attemptCount"], row["deliveryCount"]) == (
        "DEAD", "Execution outcome unknown", 1, 1,
    )
    worker.process.assert_called_once_with("a")


def test_missing_after_preflight_does_not_confirm_a_delivery(worker, monkeypatch):
    task_id = "raw-completion-a"
    worker.queue.submit("a")
    row = worker.inbox.get(task_id)
    monkeypatch.setattr(worker.inbox, "get", Mock(side_effect=[row, None]))
    change = Mock()
    monkeypatch.setattr(worker.inbox, "change", change)
    assert worker.restart().handle_event({"taskId": task_id}) == EMPTY | {"skipped": 1}
    worker.process.assert_not_called()
    change.assert_not_called()
    worker.audit.assert_called_once_with(task_id, "missing-task")


def test_restart_finishes_remaining_tasks_after_process_interruption(worker):
    for video_id in ("a", "b", "c"):
        worker.queue.submit(video_id)
    event = {"taskIds": ["raw-completion-a", "raw-completion-b", "raw-completion-c"]}
    worker.process.side_effect = [None, SystemExit(), None]
    with pytest.raises(SystemExit):
        worker.restart().handle_event(event)
    restarted = worker.restart()
    assert restarted.handle_event(event) == EMPTY | {"processed": 1, "skipped": 2}
    assert worker.process.call_args_list == [call("a"), call("b"), call("c")]
    worker.queue.clock.return_value += timedelta(minutes=5)
    assert restarted.handle_event({"action": "timer", "limit": 1}) == EMPTY | {"recovered": 1}
    assert worker.inbox.get("raw-completion-b")["errorMessage"] == "Execution outcome unknown"


@pytest.mark.parametrize("event", [{"action": "timer", "limit": 1}, {"action": "recover", "limit": 1},
                                   {"action": "recover", "taskIds": ["raw-completion-a", "raw-completion-b"]}])
def test_recovery_drains_ready_and_redispatched_tasks(worker, event):
    worker.queue.submit("a")
    worker.queue.clock.return_value += timedelta(minutes=5)
    worker.queue.submit("b")
    assert worker.restart().handle_event(event) == EMPTY | {"processed": 2, "recovered": 1}
    assert {args.args[0] for args in worker.process.call_args_list} == {"a", "b"}


@pytest.mark.parametrize("event", [None, {}, {"taskIds": []}, {"action": "timer"}, {"action": "recover"}])
def test_empty_event_or_inbox_is_quiet(worker, event):
    assert worker.restart().handle_event(event) == EMPTY
    worker.process.assert_not_called()
    worker.audit.assert_not_called()


@pytest.mark.parametrize("event", [b'{"taskId":"raw-completion-a"}',
                                   {"action": "consume", "taskId": "raw-completion-a"}])
def test_composition_is_opt_in_and_fc_event_uses_it(worker, monkeypatch, event):
    database = Mock(side_effect=AssertionError("Composition should be lazy"))
    options = dict(profile="prod", local_clock=worker.queue.clock, display_timezone=ZoneInfo("Asia/Shanghai"),
                   worker=0, datacenter=0, raw_completion_queue=worker.queue,
                   task_event_worker=SimpleNamespace(process=worker.process))
    default = build_backend_application(database, object(), **options)
    assert default.task_events is None
    with pytest.raises(ValueError, match="disabled"):
        default.handle_event({"taskId": "raw-completion-a"})
    enabled = build_backend_application(database, object(), task_events=True, **options)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: SimpleNamespace(application=enabled))
    worker.queue.submit("a")
    assert backend_fc.handler(event, None) == EMPTY | {"processed": 1}
    worker.process.assert_called_once_with("a")
    database.assert_not_called()


def test_mongo_cursor_uses_batch_size_without_capping_the_scan():
    inbox, delivery = Mock(), Mock()
    scanned = MongoEventInbox(inbox, delivery)
    for read, query in ((scanned.pending, delivery.pending), (scanned.due, inbox.due)):
        assert read(NOW, 1) is query.return_value.sort.return_value.batch_size.return_value
        query.assert_called_once_with(NOW, 0)
        query.return_value.sort.assert_called_once_with("_id", 1)
        query.return_value.sort.return_value.batch_size.assert_called_once_with(1)


def test_enabled_fc_timer_drains_raw_and_preserves_cloud_recovery(runtime, config, monkeypatch):
    config["ENABLE_TASK_EVENTS"] = "true"
    enabled = backend_runtime.build_from_env(config)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: enabled)
    ingest = Mock(return_value=EMPTY | {"processed": 3, "recovered": 2})
    submissions = Mock(return_value=4)
    callbacks = Mock(return_value=5)
    monkeypatch.setattr(TaskEvents, "handle_event", ingest)
    monkeypatch.setattr(type(enabled.submissions), "recover", submissions)
    monkeypatch.setattr(type(enabled.application.cloud_callback.callbacks), "recover", callbacks)
    event = {"triggerName": "timer", "triggerTime": "now", "payload": '{"limit":1}'}
    assert backend_fc.handler(event, None) == dict(rawRecovered=2, rawConsumed=3, cloudScanned=4, callbacksScanned=5)
    ingest.assert_called_once_with({"action": "recover", "limit": 1})
    submissions.assert_called_once_with(None)
    callbacks.assert_called_once_with(None)
