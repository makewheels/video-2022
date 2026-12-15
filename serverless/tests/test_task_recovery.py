from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient
from test_file_uploads import backend
from test_file_uploads import database as database
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_raw_file_completion import MongoRawFileCompletion
from video_serverless.adapters.mongo_task_inbox import MongoTaskInbox
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.business.raw_file_completion import RawFileCompletion
from video_serverless.business.task_recovery import RawTaskQueue
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH
from video_serverless.recovery_application import RecoveryApplication

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LEASE = timedelta(minutes=5)


class MemoryInbox:
    def __init__(self):
        self.rows = {}

    def create(self, document):
        return deepcopy(self.rows.setdefault(document["_id"], document))

    def get(self, task_id):
        return deepcopy(self.rows.get(task_id))

    def change(self, row, fields):
        current = self.rows[row["_id"]]
        if all(current[k] == row[k] for k in ("attemptId", "status", "deadline", "deliveryCount")):
            current.update(fields)
            return deepcopy(current)

    def due(self, now, limit):
        return [deepcopy(row) for row in self.rows.values()
                if row["status"] in {"CREATED", "SUBMITTED", "PROCESSING"} and row["deadline"] <= now][:limit]


@pytest.fixture
def queue():
    return RawTaskQueue(MemoryInbox(), Mock(), Mock(return_value=NOW), max_deliveries=2)


def test_crash_after_insert_before_claim(queue, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(queue.inbox, "change", Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            queue.submit("v")
    recovered = RawTaskQueue(queue.inbox, queue.delivery, queue.clock)
    assert recovered.recover() == 1
    recovered.delivery.send.assert_called_once_with("raw-completion-v", "raw-completion-v", 1)
    assert recovered.inbox.get("raw-completion-v")["payloadSnapshot"] == {"videoId": "v"}


def test_unknown_send_stale_delivery_and_deadline(queue):
    queue.delivery.send.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        queue.submit("v")
    with pytest.raises(RuntimeError):
        queue.submit("v")
    old = queue.delivery.send.call_args.args
    queue.clock.return_value += LEASE - timedelta(milliseconds=1)
    assert queue.recover() == 0
    queue.clock.return_value += timedelta(milliseconds=1)
    worker = Mock()
    queue.consume(*old, worker)
    queue.delivery.send.side_effect = None
    assert queue.recover() == 1
    queue.consume(*old, worker)
    worker.assert_not_called()
    queue.clock.return_value += LEASE
    assert queue.recover() == 1
    assert queue.inbox.get(old[0])["status"] == "DEAD"
    assert queue.inbox.get(old[0])["attemptCount"] == 1
    with pytest.raises(RuntimeError):
        queue.submit("v")
    assert queue.recover() == 0 and queue.delivery.send.call_count == 2


def test_fast_delivery_duplicate_and_terminal_ack(queue):
    process = Mock()
    queue.delivery.send.side_effect = lambda *message: queue.consume(*message, process)
    queue.submit("v")
    queue.submit("v")
    queue.consume(*queue.delivery.send.call_args.args, process)
    process.assert_called_once_with("v")
    assert queue.inbox.get("raw-completion-v")["status"] == "SUCCEEDED"
    assert queue.recover() == 0 and queue.delivery.send.call_count == 1


def test_late_transport_confirmation_cannot_report_success_after_dead_letter(queue):
    queue = replace(queue, max_deliveries=1)
    task_id = "raw-completion-v"

    def confirm_after_lease_expiry(*args):
        queue.clock.return_value += queue.lease
        assert queue.recover() == 1

    queue.delivery.send.side_effect = confirm_after_lease_expiry
    with pytest.raises(RuntimeError, match="unconfirmed or dead"):
        queue.submit(video_id="v")

    dead = queue.inbox.get(task_id)
    assert (dead["status"], dead["deliveryConfirmed"], dead["attemptId"], dead["deliveryCount"]) == (
        "DEAD", False, task_id, 1,
    )
    process = Mock()
    restarted = replace(queue)
    assert not restarted.consume(task_id=task_id, attempt_id=task_id, delivery_count=1, process=process)
    assert restarted.recover() == 0
    assert restarted.inbox.get(task_id) == dead
    process.assert_not_called()
    queue.delivery.send.assert_called_once_with(task_id, task_id, 1)


def test_crash_during_processing_keeps_intent_for_reconciliation(queue):
    queue.submit("v")
    process = Mock(side_effect=SystemExit)
    message = queue.delivery.send.call_args.args
    with pytest.raises(SystemExit):
        queue.consume(*message, process)
    queue.consume(*message, process)
    queue.clock.return_value += LEASE
    assert queue.recover() == 1
    queue.consume(*message, process)
    process.assert_called_once_with("v")
    assert queue.inbox.get(message[0])["errorMessage"] == "Execution outcome unknown"


def test_real_inbox_http_worker_and_timer(database):
    inbox = MongoTaskInbox(lambda: database)
    inbox.ensure_indexes()
    clock = Mock(return_value=NOW)
    queue = RawTaskQueue(inbox, Mock(), clock)
    app = RecoveryApplication(queue, RawFileCompletion(MongoRawFileCompletion(lambda: database), Mock(), Mock(), clock))
    database.video.insert_one({"_id": "v", "rawFileId": "f", "status": "CREATED", "transcodeMode": "LOCAL"})
    database.file.insert_one({"_id": "f", "fileStatus": "READY"})
    with TestClient(create_user_asgi(backend(database, raw_completion_queue=queue))) as client:
        response = client.get(RAW_COMPLETION_PATH, params={"videoId": "v"}, headers={"token": "fixture-upload-token"})
        assert response.json()["code"] == 0
    first = queue.delivery.send.call_args.args
    observed = inbox.get(first[0])
    clock.return_value += LEASE
    assert app.recover() == 1
    assert inbox.change(observed, {"status": "DEAD"}) is None
    app.consume(*first)
    assert database.video.find_one({"_id": "v"})["status"] == "CREATED"
    app.consume(*queue.delivery.send.call_args.args)
    assert database.video.find_one({"_id": "v"})["status"] == "PREPARE_TRANSCODING"
    assert inbox.get(first[0])["status"] == "SUCCEEDED"
    assert app.recover() == 0
