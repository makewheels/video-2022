"""Exercise YouTube's raw completion against the existing FC recovery entry point."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from test_backend_runtime import config as config
from test_backend_runtime import runtime as runtime
from test_paid_task_guard import Inbox
from test_task_recovery import MemoryInbox

from video_serverless import backend_bootstrap, backend_fc, backend_runtime
from video_serverless.adapters import mongo_cloud_tasks
from video_serverless.adapters.fc_task_events import MongoEventInbox
from video_serverless.business.task_recovery import RawTaskQueue

NOW = datetime(2026, 12, 16, tzinfo=UTC)
TASK_ID = "fc-PROBE-v"
RAW_ID = "raw-completion-v"
KEY = "videos/u/202612/v/raw/f/f.webm"


class RawInbox(MemoryInbox):
    def due(self, now, limit, *, statuses):
        return [deepcopy(row) for row in self.rows.values()
                if row["status"] in statuses and row["deadline"] <= now][:limit]

    def pending(self, now, limit):
        return [deepcopy(row) for row in self.rows.values()
                if row["status"] == "SUBMITTED" and row["deliveryConfirmed"] and row["deadline"] > now][:limit]


@pytest.mark.parametrize("interruption", ["before-commit", "after-commit"])
def test_youtube_raw_handoff_recovers_across_fc_restart(runtime, config, monkeypatch, interruption):
    config["ENABLE_YOUTUBE_RAW_HANDOFF"] = "true"
    config["ENABLE_TASK_EVENTS"] = "true"
    config["ENABLE_TASK_DEADLINES"] = "true"
    videos = {
        "v": {"_id": "v", "videoType": "YOUTUBE", "rawFileId": "f", "status": "CREATED", "coverId": "thumbnail"},
        "other": {"_id": "other", "videoType": "YOUTUBE", "transcodeMode": "LOCAL",
                  "rawFileId": "local-f", "status": "CREATED"},
    }
    files = {
        "f": {"_id": "f", "key": KEY, "fileStatus": "READY"},
        "local-f": {"_id": "local-f", "key": "local.webm", "fileStatus": "READY"},
    }
    raw_store = Mock()
    raw_store.video.side_effect = lambda video_id: deepcopy(videos.get(video_id))
    raw_store.file.side_effect = lambda file_id: deepcopy(files.get(file_id))
    raw_store.by_md5.return_value = None

    def update_status(video_id, status, *, expected_status=None):
        if expected_status is not None and videos[video_id]["status"] != expected_status:
            return False
        videos[video_id]["status"] = status
        return True

    raw_store.update_status.side_effect = update_status
    raw_objects = Mock()
    raw_objects.md5.return_value = "digest"
    rows = Inbox()
    transaction_session = object()
    video_collection = Mock()

    def update_one(query, update, *, session):
        assert session is transaction_session
        videos[query["_id"]].update(update["$set"])
        return SimpleNamespace(matched_count=1)

    video_collection.update_one.side_effect = update_one
    db = SimpleNamespace(video=video_collection)
    collection = Mock()

    def insert(query, update, *, upsert, return_document, session):
        assert query == {"_id": TASK_ID} and upsert and session is transaction_session
        return rows.create(update["$setOnInsert"])

    collection.find_one_and_update.side_effect = insert

    def transaction(database, video_id, operation):
        assert database is db
        before = deepcopy((videos, rows.rows))
        try:
            return operation(transaction_session, deepcopy(videos[video_id]))
        except BaseException:
            previous_videos, previous_rows = before
            videos.update(previous_videos)
            rows.rows = previous_rows
            raise

    class CloudInbox(mongo_cloud_tasks.MongoCloudTaskInbox):
        @property
        def collection(self):
            return collection

        def change(self, observed, fields):
            return rows.change(observed, fields)

        def get(self, task_id):
            return rows.get(task_id)

        def due(self, now, limit):
            return rows.due(now, limit)

    raw_rows = RawInbox()
    clock = Mock()
    clock.now.return_value = NOW
    submit = Mock(return_value=(202, "fixture-request"))
    monkeypatch.setattr(backend_runtime, "datetime", clock)
    monkeypatch.setattr(backend_runtime, "MongoRawFileCompletion", lambda db: raw_store)
    monkeypatch.setattr(backend_bootstrap, "MongoRawFileCompletion", lambda db: raw_store)
    monkeypatch.setattr(backend_runtime, "MongoTaskInbox", lambda db: raw_rows)
    monkeypatch.setattr(backend_runtime, "MongoRawDelivery", lambda inbox: Mock())
    monkeypatch.setattr(backend_runtime, "RawTaskQueue", lambda inbox, delivery, clock: RawTaskQueue(
        inbox=inbox, delivery=delivery, clock=clock, lease=timedelta(seconds=10)))
    monkeypatch.setattr(MongoEventInbox, "pending", lambda self, now, size: raw_rows.pending(now, size))
    monkeypatch.setattr(backend_runtime, "OssRawObjects", lambda bucket: raw_objects)
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda provider: CloudInbox(lambda: db))
    monkeypatch.setattr(mongo_cloud_tasks, "with_active_video", transaction)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active", lambda self, video_id: video_id in videos)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "source", lambda self, video_id: (KEY, "videos/u/202612/v"))
    monkeypatch.setattr(backend_runtime.FcHttpClient, "submit", submit)
    monkeypatch.setattr(type(runtime.application.cloud_callback.callbacks), "recover", Mock(return_value=0))

    first = backend_runtime.build_from_env(config)
    assert first.application.task_events.queue.worker.tasks is first.submissions
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: first)
    first.application.raw_completion.requests.accept(video_id="v")
    first.application.raw_completion.requests.accept(video_id="other")
    initial_delivery = {"taskId": RAW_ID, "deliveryCount": 1}
    with monkeypatch.context() as interrupted:
        if interruption == "before-commit":
            interrupted.setattr(video_collection.update_one, "side_effect", SystemExit)
        else:
            interrupted.setattr(type(first.submissions), "dispatch", Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            backend_fc.handler(initial_delivery, None)
    submit.assert_not_called()
    claimed = raw_rows.get(RAW_ID)
    assert claimed["status"] == "PROCESSING"

    restarted = backend_runtime.build_from_env(config)
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: restarted)
    recover = {"action": "recover"}
    if interruption == "before-commit":
        assert videos["v"]["status"] == "PREPARE_TRANSCODING" and rows.get(TASK_ID) is None
    else:
        assert videos["v"]["status"] == "TRANSCODING"
        assert rows.get(TASK_ID)["status"] == "CREATED"
    recovered = backend_fc.handler(recover, None)
    assert recovered["cloudScanned"] == int(interruption == "after-commit")
    assert recovered["rawConsumed"] == 1
    assert raw_rows.get("raw-completion-other")["status"] == "SUCCEEDED"
    assert videos["other"]["status"] == "PREPARE_TRANSCODING"
    clock.now.return_value = claimed["deadline"]
    assert backend_fc.handler(recover, None)["rawRecovered"] == 1
    retry = raw_rows.get(RAW_ID)
    assert retry["status"] == "RETRY_PENDING" and retry["deadline"] > claimed["deadline"]
    clock.now.return_value = retry["deadline"]
    assert backend_fc.handler(recover, None)["rawConsumed"] == 1
    completed = raw_rows.get(RAW_ID)
    assert completed["status"] == "SUCCEEDED" and completed["deliveryCount"] == 2
    assert backend_fc.handler(initial_delivery, None)["skipped"] == 1
    assert raw_rows.get(RAW_ID) == completed

    row = rows.get(TASK_ID)
    assert row["status"] == "SUBMITTED" and row["fcRequestId"] == "fixture-request"
    assert row["payloadSnapshot"]["inputKey"] == KEY
    assert "youtubeRawFileId" not in row["payloadSnapshot"]
    assert videos["v"]["status"] == "TRANSCODING" and videos["v"]["coverId"] == "thumbnail"
    assert set(rows.rows) == {TASK_ID}
    assert backend_fc.handler(recover, None)["cloudScanned"] == 0
    submit.assert_called_once()
    assert raw_objects.md5.call_args_list == [call(KEY)] * (2 if interruption == "before-commit" else 1)
    raw_objects.delete.assert_not_called()


def test_youtube_raw_handoff_is_opt_in(runtime, config):
    assert runtime.raw.worker.youtube_raw_handoff is False
    config["ENABLE_YOUTUBE_RAW_HANDOFF"] = "true"
    enabled = backend_runtime.build_from_env(config)
    assert enabled.raw.worker.youtube_raw_handoff is True
    assert enabled.application.routing.methods == runtime.application.routing.methods


@pytest.mark.parametrize("changed", [
    {"transcodeMode": "LOCAL"}, {"rawFileId": "replacement"}, {"status": "READY"}, {"videoType": "USER_UPLOAD"},
])
def test_stale_youtube_handoff_cannot_create_probe(monkeypatch, changed):
    db = Mock()
    video = {"_id": "v", "videoType": "YOUTUBE", "rawFileId": "f", "status": "PREPARE_TRANSCODING"} | changed
    session = object()
    monkeypatch.setattr(mongo_cloud_tasks, "with_active_video", lambda db, video_id, operation: operation(
        session, video))
    inbox = mongo_cloud_tasks.MongoCloudTaskInbox(lambda: db)
    assert inbox.create(document={"_id": TASK_ID, "videoId": "v", "youtubeRawFileId": "f"}) is None
    db.get_collection.assert_not_called()
    db.video.update_one.assert_not_called()
