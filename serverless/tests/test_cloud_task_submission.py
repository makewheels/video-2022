import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from threading import Lock
from unittest.mock import Mock

import pytest

from video_serverless.adapters.mongo_cloud_tasks import MongoCloudMedia
from video_serverless.business.cloud_task_submission import CPU, CloudTaskSubmission
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, CloudTaskCallbackApplication
from video_serverless.ports.request_identity import RequestMetadata


class Inbox:
    def __init__(self):
        self.rows = {}
        self.lock = Lock()

    def create(self, row):
        with self.lock:
            return deepcopy(self.rows.setdefault(row["_id"], row))

    def get(self, key):
        with self.lock:
            return deepcopy(self.rows.get(key))

    def change(self, row, fields):
        with self.lock:
            current = self.rows[row["_id"]]
            if all(current[k] == row[k] for k in ("status", "deadline", "attemptId")):
                current.update(fields)
                return deepcopy(current)

    def due(self, now, limit):
        with self.lock:
            return [deepcopy(r) for r in self.rows.values() if r["deadline"] <= now and
                    r["status"] in {"SUBMITTED", "CREATED", "RETRY_WAIT", "PROCESSING"}][:limit]


@pytest.fixture
def tasks():
    media = Mock()
    media.source.return_value = ("source.mp4", "videos/u/202612/v")
    media.prepare_cover.return_value = ("c", "videos/u/202612/v/cover/c/f.jpg")
    return CloudTaskSubmission(Inbox(), media, Mock(submit=Mock(return_value=(202, "request"))),
                               Mock(), Mock(return_value=datetime(2026, 12, 1, tzinfo=UTC)), Mock(),
                               "bucket", "endpoint", "https://example.invalid" + CALLBACK_PATH,
                               lambda n: "t" * n, lambda: 500)


def callback(tasks, key, status="SUCCEEDED", **extra):
    row = tasks.inbox.get(key)
    body = dict(taskId=key, attemptId=row["attemptId"], status=status,
                outputManifestKey=row["payloadSnapshot"]["outputDir"] + "/result.json")
    return CloudTaskCallbackApplication(tasks, "test").handle(body | extra)


def manifest(tasks, key, **extra):
    row = tasks.inbox.get(key)
    return dict(schemaVersion=1, taskId=key, attemptId=row["attemptId"], operation=row["operation"], **extra)


def test_concurrent_submission_and_persisted_state_at_send(tasks):
    def send(provider, payload):
        row = tasks.inbox.get(payload["taskId"])
        assert row["status"] == "SUBMITTED" and row["payloadSnapshot"] == payload
        assert provider == CPU and payload["transcodeId"] is None
        return 202, "request"

    tasks.client.submit.side_effect = send
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(tasks.transcode, ["v"] * 20))
        list(pool.map(tasks.cover, ["v"] * 20))
    assert tasks.client.submit.call_count == 2


def test_crash_after_prepare_before_dispatch(tasks, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(tasks, "dispatch", Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            tasks.cover("v")
    tasks.recover()
    tasks.cover("v")
    tasks.client.submit.assert_called_once()
    assert tasks.inbox.get("fc-COVER-c")["fcRequestId"] == "request"


@pytest.mark.parametrize("outcome", [SystemExit(), TimeoutError(), (503, None)])
def test_unknown_after_claim_keeps_deadline_and_never_resends(tasks, outcome):
    if isinstance(outcome, BaseException):
        tasks.client.submit.side_effect = outcome
    else:
        tasks.client.submit.return_value = outcome
    if isinstance(outcome, SystemExit):
        with pytest.raises(SystemExit):
            tasks.cover("v")
    else:
        tasks.cover("v")
    tasks.cover("v")
    tasks.recover()
    row = tasks.inbox.get("fc-COVER-c")
    assert row["status"] == "SUBMITTED"
    tasks.clock.return_value = row["deadline"]
    tasks.recover()
    dead = tasks.inbox.get(row["_id"])
    assert dead["status"] == "DEAD" and "unknown" in dead["errorMessage"]
    tasks.client.submit.assert_called_once()


def test_throttle_reuses_attempt_and_dead_letters_thirtieth_rejection(tasks):
    tasks.client.submit.return_value = (429, None)
    tasks.cover("v")
    key = "fc-COVER-c"
    first = tasks.inbox.get(key)
    for count in range(1, 30):
        row = tasks.inbox.get(key)
        assert row["submitFailures"] == count and row["attemptId"] == first["attemptId"]
        tasks.clock.return_value += timedelta(minutes=1)
        tasks.recover()
    assert tasks.inbox.get(key)["status"] == "DEAD"
    assert tasks.client.submit.call_count == 30


def test_retryable_failure_then_dead_and_old_callback_ignored(tasks):
    tasks.cover("v")
    key = "fc-COVER-c"
    first = tasks.inbox.get(key)
    callback(tasks, key, "FAILED", errorMessage="encoder failed")
    row = tasks.inbox.get(key)
    assert row["attemptCount"] == 2 and row["status"] == "RETRY_WAIT"
    assert row["attemptId"].startswith(first["attemptId"] + "-")
    tasks.clock.return_value = row["deadline"]
    tasks.recover()
    assert callback(tasks, key, attemptId=first["attemptId"]) == 200
    callback(tasks, key, "FAILED", errorMessage="encoder failed")
    assert tasks.inbox.get(key)["errorMessage"] == "encoder failed"
    assert tasks.inbox.get(key)["status"] == "DEAD" and tasks.client.submit.call_count == 2


def test_fast_callback_and_late_failure_preserve_success(tasks):
    def send(provider, payload):
        key = payload["taskId"]
        tasks.objects.manifest.return_value = manifest(tasks, key, imageKey=payload["imageKey"])
        assert callback(tasks, key) == 200
        return 202, "too late"

    tasks.client.submit.side_effect = send
    tasks.cover("v")
    key = "fc-COVER-c"
    row = tasks.inbox.get(key)
    assert row["status"] == "SUCCEEDED" and "fcRequestId" not in row
    assert callback(tasks, key) == callback(tasks, key, "FAILED") == 200
    tasks.media.finish.assert_called_once()
    tasks.media.failed.assert_not_called()


def test_probe_prepares_every_lane_before_first_send(tasks):
    tasks.transcode("v")
    key = "fc-PROBE-v"
    tasks.objects.manifest.return_value = manifest(tasks, key, mediaInfo={
        "displayHeight": 1080, "displayWidth": 1920, "videoCodec": "h264", "pixFmt": "yuv420p",
        "dynamicRange": "SDR", "durationMs": 60000})

    def send(provider, payload):
        assert tasks.media.prepare_lane.call_count == 2
        for profile in ("720p", "1080p"):
            assert tasks.inbox.get("fc-TRANSCODE-tr_fc_v_" + profile)
        assert tasks.media.playlist.call_args.args[1] == payload["playlistKey"]
        assert (provider == CPU) == (payload["profile"] == "1080p")
        return 202, "request"

    tasks.client.submit.side_effect = send
    assert callback(tasks, key) == 200
    assert tasks.client.submit.call_count == 3


@pytest.mark.parametrize(("statuses", "expected"), [
    (["FAILED", "FINISHED"], "TRANSCODING_PARTLY_COMPLETE"),
    (["CREATED", "FINISHED"], "TRANSCODING_PARTLY_COMPLETE"),
    (["FINISHED", "FINISHED"], "READY"), (["FAILED", "FAILED"], "TRANSCODE_FAILED")])
def test_video_aggregation_guards_ready(statuses, expected):
    media = MongoCloudMedia(Mock(), Mock(), Mock(), UTC, "")
    media.video = Mock(return_value={"transcodeIds": ["a", "b"]})
    collection = Mock()
    media.collection = Mock(return_value=collection)
    collection.find.return_value = [{"status": value} for value in statuses]
    media.aggregate("v")
    match, update = collection.update_one.call_args.args
    assert "READY" in match["status"]["$nin"] and update == {"$set": {"status": expected}}


@pytest.mark.parametrize(("content", "secret", "status", "code"), [
    (b"{", "", 200, 1), (b"{}", "", 403, None), (b"{}", "test", 400, 0),
    (b'{"taskId":"missing","attemptId":"a","status":"?"}', "test", 404, 0)])
def test_callback_http_contract(tasks, content, secret, status, code):
    request = RequestMetadata("POST", CALLBACK_PATH, "", "", (("X-Callback-Secret", secret),))
    result = CloudTaskCallbackApplication(tasks, "test").dispatch(request, content).response
    assert result.status == status
    if code is None:
        assert result.body == b""
    else:
        assert json.loads(result.body)["code"] == code
