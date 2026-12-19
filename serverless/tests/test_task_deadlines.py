from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from test_task_recovery import LEASE, NOW, MemoryInbox

from video_serverless import backend_fc
from video_serverless.adapters.mongo_task_deadlines import build_task_deadline_store
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.task_deadlines import DEADLINE_EXPIRED, RETRY_PENDING, TaskDeadlines
from video_serverless.business.task_recovery import RawTaskQueue

TASK_ID = "raw-completion-v"
BACKOFF = timedelta(minutes=1)


class DeadlineInbox(MemoryInbox):
    def __init__(self):
        super().__init__()
        self.lock = Lock()
        self.write_calls = 0
        self.successful_writes = 0

    def change(self, row, fields):
        with self.lock:
            self.write_calls += 1
            updated = super().change(row, fields)
            self.successful_writes += updated is not None
            return updated

    def due(self, now, limit, *, statuses):
        rows = sorted(self.rows.values(), key=lambda row: row["deadline"])
        return [self.get(row["_id"]) for row in rows
                if row["status"] in statuses and row["deadline"] <= now][:limit]

    def processing(self, task_id=TASK_ID, **fields):
        return self.create({
            "_id": task_id, "status": "PROCESSING", "attemptId": "old-attempt",
            "deadline": NOW, "deliveryCount": 1, "deliveryConfirmed": True,
            "payloadSnapshot": {"videoId": "v"},
        } | fields)


@pytest.fixture
def deadlines():
    return TaskDeadlines(DeadlineInbox(), Mock(return_value=NOW), lambda: "new-attempt", max_attempts=2)


def test_due_legacy_task_becomes_recoverable_and_increments_attempts(deadlines):
    deadlines.store.processing()
    row, = deadlines.recover()
    assert row["status"] == RETRY_PENDING
    assert row["attempts"] == 1
    assert row["deadline"] == NOW + BACKOFF
    assert row["errorMessage"] == DEADLINE_EXPIRED
    assert deadlines.store.get(TASK_ID) == row


def test_restart_dispatches_persisted_command_without_spending_attempt(deadlines, monkeypatch):
    delivery = Mock()
    queue = RawTaskQueue(inbox=deadlines.store, delivery=delivery, clock=deadlines.clock, deadlines=deadlines)
    with monkeypatch.context() as patch:
        patch.setattr(queue.inbox, "change", Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            queue.submit("v")
    created = queue.inbox.get(TASK_ID)
    assert created["status"] == "CREATED"
    assert created["deadline"] == NOW
    delivery.send.assert_not_called()

    restarted = RawTaskQueue(inbox=queue.inbox, delivery=delivery, clock=queue.clock, deadlines=deadlines)
    assert restarted.recover(limit=1) == 1
    sent = queue.inbox.get(TASK_ID)
    assert (sent["status"], sent["attempts"], sent["attemptId"], sent["deadline"]) == (
        "SUBMITTED", 0, created["attemptId"], NOW + LEASE,
    )
    delivery.send.assert_called_once_with(TASK_ID, created["attemptId"], 1)
    assert restarted.recover_task(created) is False
    process = Mock()
    assert restarted.consume(task_id=TASK_ID, attempt_id=created["attemptId"], delivery_count=1, process=process)
    process.assert_called_once_with("v")


def test_accepted_delivery_with_lost_response_waits_for_lease(deadlines):
    accepted = []

    def send(task_id, attempt_id, delivery_count):
        accepted.append((task_id, attempt_id, delivery_count))
        if delivery_count == 1:
            raise TimeoutError("acceptance response lost")

    delivery = Mock(send=send)
    queue = RawTaskQueue(inbox=deadlines.store, delivery=delivery, clock=deadlines.clock, deadlines=deadlines)
    with pytest.raises(TimeoutError, match="acceptance response lost"):
        queue.submit(video_id="v")

    unconfirmed = queue.inbox.get(TASK_ID)
    assert (unconfirmed["status"], unconfirmed["deadline"], unconfirmed["attempts"],
            unconfirmed["deliveryConfirmed"]) == ("SUBMITTED", NOW + LEASE, 0, False)
    restarted = RawTaskQueue(inbox=queue.inbox, delivery=delivery, clock=queue.clock, deadlines=deadlines)
    deadlines.clock.return_value = unconfirmed["deadline"] - timedelta(milliseconds=1)
    assert restarted.recover() == 0
    assert restarted.inbox.get(TASK_ID) == unconfirmed
    assert accepted == [(TASK_ID, TASK_ID, 1)]

    deadlines.clock.return_value = unconfirmed["deadline"]
    assert restarted.recover() == 1
    waiting = restarted.inbox.get(TASK_ID)
    assert (waiting["status"], waiting["attempts"], waiting["deadline"]) == (
        RETRY_PENDING, 1, NOW + LEASE + BACKOFF,
    )
    assert restarted.recover() == 0
    assert accepted == [(TASK_ID, TASK_ID, 1)]

    deadlines.clock.return_value = waiting["deadline"]
    assert restarted.recover() == 1
    assert accepted == [(TASK_ID, TASK_ID, 1), (TASK_ID, TASK_ID, 2)]
    process = Mock()
    assert not restarted.consume(task_id=TASK_ID, attempt_id=TASK_ID, delivery_count=1, process=process)
    assert restarted.consume(task_id=TASK_ID, attempt_id=TASK_ID, delivery_count=2, process=process)
    process.assert_called_once_with("v")
    completed = restarted.inbox.get(TASK_ID)
    assert (completed["status"], completed["attemptId"], completed["attemptCount"]) == ("SUCCEEDED", TASK_ID, 1)


def test_expiration_scan_does_not_spend_budget_or_scan_slot_on_unsent_command(deadlines):
    created = deadlines.store.processing(status="CREATED", deliveryCount=0, deliveryConfirmed=False,
                                         deadline=NOW - LEASE)
    deadlines.store.processing(task_id="raw-completion-other")
    assert deadlines.expire(created, NOW) is None
    expired, = deadlines.recover(limit=1)
    assert expired["_id"] == "raw-completion-other"
    assert expired["status"] == RETRY_PENDING
    assert deadlines.store.get(TASK_ID) == created
    assert deadlines.store.write_calls == 1


def test_future_task_is_untouched(deadlines):
    future = deadlines.store.processing(deadline=NOW + timedelta(milliseconds=1))
    assert deadlines.recover() == []
    assert deadlines.store.get(TASK_ID) == future
    assert deadlines.store.write_calls == 0


def test_exhausted_task_is_dead_lettered_and_excluded(deadlines):
    deadlines.store.processing(attempts=1)
    row, = deadlines.recover()
    assert row["status"] == "DEAD" and row["attempts"] == 2
    assert row["deadLetter"] == {"attemptId": "old-attempt", "errorMessage": DEADLINE_EXPIRED, "time": NOW}
    assert deadlines.recover() == []
    assert deadlines.store.write_calls == 1


def test_requeue_resets_budget_and_records_reason(deadlines):
    deadlines.store.processing(attempts=1)
    dead, = deadlines.recover()
    deadlines.clock.return_value += LEASE
    row = deadlines.requeue(TASK_ID, "已修复输入")
    assert (row["status"], row["attempts"], row["attemptId"], row["deadline"]) == (
        RETRY_PENDING, 0, "new-attempt", deadlines.clock.return_value,
    )
    assert row["requeue"] == {"reason": "已修复输入", "time": row["deadline"], "deadLetter": dead["deadLetter"]}
    assert row["payloadSnapshot"] == dead["payloadSnapshot"]
    assert row["errorMessage"] is row["finishTime"] is row["deadLetter"] is None
    assert deadlines.requeue(TASK_ID, "重复请求") is None
    queue = RawTaskQueue(deadlines.store, Mock(), deadlines.clock, deadlines=deadlines)
    assert queue.recover() == 1
    worker = Mock()
    queue.consume(TASK_ID, "old-attempt", 1, worker)
    worker.assert_not_called()
    assert queue.consume(TASK_ID, "new-attempt", 1, worker)
    worker.assert_called_once_with("v")


def test_empty_scan_writes_nothing(deadlines):
    deadlines.store.processing(status="SUCCEEDED", finishTime=NOW)
    assert deadlines.recover() == []
    assert deadlines.recover() == []
    assert deadlines.store.write_calls == 0
    assert deadlines.store.get(TASK_ID)["finishTime"] == NOW


def test_two_scans_of_same_lease_have_one_winner(deadlines, monkeypatch):
    deadlines.store.processing()
    both_read = Barrier(2, timeout=5)
    original_due = deadlines.store.due

    def concurrent_due(*args, **kwargs):
        rows = original_due(*args, **kwargs)
        both_read.wait()
        return rows

    monkeypatch.setattr(deadlines.store, "due", concurrent_due)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: deadlines.recover(), range(2)))
    assert sorted(map(len, results)) == [0, 1]
    assert deadlines.store.successful_writes == deadlines.store.get(TASK_ID)["attempts"] == 1


def test_queue_respects_backoff_and_keeps_last_worker_error(deadlines):
    deadlines.store.processing()
    queue = RawTaskQueue(deadlines.store, Mock(), deadlines.clock, deadlines=deadlines)
    assert queue.recover() == 1
    assert queue.recover() == 0
    queue.delivery.send.assert_not_called()
    deadlines.clock.return_value += BACKOFF
    assert queue.recover() == 1
    queue.delivery.send.assert_called_once_with(TASK_ID, "old-attempt", 2)
    with pytest.raises(OSError, match="输入暂不可用"):
        queue.consume(TASK_ID, "old-attempt", 2, Mock(side_effect=OSError("输入暂不可用")))
    row = deadlines.store.get(TASK_ID)
    assert row["status"] == "DEAD"
    assert row["deadLetter"]["errorMessage"] == "输入暂不可用"
    assert queue.recover() == 0


def test_mongo_scan_filters_before_limiting_and_reuses_lease_cas(monkeypatch):
    collection = Mock()
    from video_serverless.adapters.mongo_task_inbox import MongoTaskInbox

    monkeypatch.setattr(MongoTaskInbox, "collection", property(lambda self: collection))
    store = build_task_deadline_store(Mock())
    service = TaskDeadlines(store, lambda: NOW, lambda: "new-attempt")
    cursor = service.due(NOW, 2, include_retries=True)
    collection.find.assert_called_once_with({
        "status": {"$in": ["CREATED", "SUBMITTED", "PROCESSING", RETRY_PENDING]}, "deadline": {"$lte": NOW},
    })
    collection.find.return_value.sort.return_value.limit.assert_called_once_with(2)
    assert cursor is collection.find.return_value.sort.return_value.limit.return_value
    observed = DeadlineInbox().processing()
    service.expire(observed, NOW)
    match, update = collection.find_one_and_update.call_args.args
    assert match == {key: observed[key] for key in ("_id", "status", "deadline", "attemptId", "deliveryCount")}
    assert update["$set"]["status"] == RETRY_PENDING and update["$set"]["attempts"] == 1


def test_opt_in_wires_targeted_recovery_and_private_requeue(deadlines, monkeypatch):
    queue = RawTaskQueue(deadlines.store, Mock(), deadlines.clock)
    database = Mock(side_effect=AssertionError("Composition should be lazy"))
    options = dict(profile="prod", local_clock=queue.clock, display_timezone=ZoneInfo("UTC"), worker=0, datacenter=0,
                   raw_completion_queue=queue, task_event_worker=SimpleNamespace(process=Mock()), task_events=True)
    assert build_backend_application(database, object(), **options).task_deadlines is None
    app = build_backend_application(database, object(), task_deadlines=True, **options)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: SimpleNamespace(application=app))
    deadlines.store.processing(attempts=2)
    result = backend_fc.handler({"action": "recover", "taskId": TASK_ID}, None)
    assert result == {"recovered": 1, "processed": 0, "skipped": 0}
    assert deadlines.store.get(TASK_ID)["status"] == "DEAD"
    assert backend_fc.handler({"action": "requeue", "taskId": TASK_ID, "reason": "修复"}, None) == {"requeued": True}
    assert deadlines.store.get(TASK_ID)["status"] == RETRY_PENDING
    database.assert_not_called()
