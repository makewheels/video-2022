import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from test_backend_runtime import config as config
from test_backend_runtime import runtime as runtime
from test_cloud_task_callback import PLAYLIST
from test_cloud_task_callback import env as env
from test_paid_task_guard import Inbox

from video_serverless import backend_fc, backend_runtime
from video_serverless.adapters import mongo_cloud_tasks
from video_serverless.business.paid_task_guard import PaidState
from video_serverless.cloud_task_callback_application import CALLBACK_PATH


@pytest.mark.parametrize("paid_guard", [False, True])
def test_fc_restart_isolates_registration_failure_and_recovers_both_lanes(
        runtime, config, env, monkeypatch, paid_guard):
    if paid_guard:
        config["ENABLE_PAID_TASK_GUARD"] = "true"
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 16, tzinfo=UTC)
    inbox = Inbox()
    send = Mock(side_effect=[(202, "request-a"), (202, "request-b")])
    lookup = Mock()
    store = env.db
    store.rows["fcTask"].clear()
    session = object()
    transcodes, videos = Mock(), Mock()
    # MongoCloudMedia reads and patches projections through this in-memory transaction boundary.
    transcodes.find.side_effect = lambda *args, **kwargs: store.rows["transcode"].values()
    transcodes.update_one.side_effect = lambda query, update: store.patch(
        "transcode", query["_id"], update["$set"])
    videos.update_one.side_effect = lambda query, update, *, session: store.patch(
        "video", query["_id"], update["$set"])
    collections = {"transcode": transcodes, "video": videos}

    monkeypatch.setattr(backend_runtime, "datetime", clock)
    monkeypatch.setattr(backend_runtime, "MongoCloudTaskInbox", lambda db: inbox)
    monkeypatch.setattr(backend_runtime.FcHttpClient, "submit", send)
    monkeypatch.setattr(mongo_cloud_tasks, "with_active_video", lambda db, video_id, operation: store.atomic(
        lambda records: operation(session, records.video(video_id))))
    monkeypatch.setattr(mongo_cloud_tasks, "MongoCompletionRecords", lambda **kwargs: store)
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "collection", lambda self, name: collections[name])
    monkeypatch.setattr(backend_runtime.MongoCloudMedia, "active",
                        lambda self, video_id: store.serialize_video(video_id))
    monkeypatch.setattr(type(runtime.raw.queue.inbox), "due", Mock(return_value=[]))
    monkeypatch.setattr(type(runtime.delivery), "pending", Mock(return_value=[]))
    monkeypatch.setattr(backend_runtime.MongoCloudTaskCallbacks, "due", store.due)
    outputs = env.app.callbacks.objects
    monkeypatch.setattr(backend_runtime, "build_upload_identifiers", lambda *args: env.app.callbacks.ids)
    registration_objects = type(runtime.local_scan.registration.objects)
    monkeypatch.setattr(registration_objects, "signed_playlist", lambda self, key: outputs.signed_playlist(key))
    monkeypatch.setattr(registration_objects, "metadata", lambda self, key: outputs.metadata(key))
    monkeypatch.setattr(registration_objects, "list_outputs", lambda self, folder: outputs.list_outputs(folder))
    manifests = {}
    monkeypatch.setattr(backend_runtime.OssCloudObjects, "manifest", lambda self, key: manifests[key])
    monkeypatch.setattr(backend_runtime.OssCloudObjects, "read_text", lambda self, key: PLAYLIST)
    monkeypatch.setattr(backend_runtime.OssCloudObjects, "size", lambda self, key: 3)

    def restart():
        rebuilt = backend_runtime.build_from_env(config, paid_task_lookup=lookup)
        monkeypatch.setattr(backend_fc, "get_runtime", lambda: rebuilt)
        return rebuilt

    def callback(row, status="SUCCEEDED", *, authorized=True):
        event = {
            "httpMethod": "POST", "path": CALLBACK_PATH,
            "headers": {"X-Callback-Secret": "fixture"} if authorized else {},
            "body": json.dumps({
                "taskId": row["_id"], "attemptId": row["attemptId"], "status": status,
                "outputManifestKey": row["payloadSnapshot"]["outputDir"] + "/result.json",
            }),
        }
        return backend_fc.handler(event, None)["statusCode"]

    initial = restart()
    tasks = initial.submissions
    submitted = {}
    for lane in ("a", "b"):
        prepared = tasks.prepare(operation="TRANSCODE", video_id="v", ref_id=lane, source="source.mp4",
                                 directory=lane, playlistKey=f"{lane}/p.m3u8")
        tasks.dispatch(row=prepared)
        row = submitted[lane] = inbox.get(prepared["_id"])
        payload = row["payloadSnapshot"]
        manifests[payload["outputDir"] + "/result.json"] = {
            "schemaVersion": 1, "taskId": row["_id"], "attemptId": row["attemptId"],
            "operation": "TRANSCODE", "playlistKey": payload["playlistKey"],
        }
        assert row["status"] == "SUBMITTED" and row["fcRequestId"] == "request-" + lane
        assert row.get("paidState") == (PaidState.ACCEPTED if paid_guard else None)

    assert callback(submitted["a"], authorized=False) == 403
    assert inbox.get(submitted["a"]["_id"]) == submitted["a"]
    with monkeypatch.context() as interrupted:
        interrupted.setattr(backend_runtime.MongoCloudMedia, "finish", Mock(side_effect=SystemExit))
        for row in submitted.values():
            with pytest.raises(SystemExit):
                callback(row)
    pending = {lane: inbox.get(row["_id"]) for lane, row in submitted.items()}
    for row in pending.values():
        assert row["status"] == "PROCESSING"
        assert row["resultManifestKey"] == row["payloadSnapshot"]["outputDir"] + "/result.json"
    assert not store.rows["file"] and not store.rows["tsFile"]

    rebuilt = restart()
    assert rebuilt.submissions is not tasks
    event = {"triggerName": "timer", "triggerTime": "now", "payload": '{"limit":2}'}
    clock.now.return_value = pending["a"]["deadline"] - timedelta(milliseconds=1)
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    assert callback(submitted["a"], "FAILED") == 200
    assert inbox.get(pending["a"]["_id"]) == pending["a"]

    # Simulate a storage failure after the playlist record was written in the transaction.
    def insert_segments(documents):
        if documents[0]["transcodeId"] == "a":
            assert store.file_by_key(submitted["a"]["payloadSnapshot"]["playlistKey"]) is not None
            raise OSError("segment registration unavailable")
        return save_segments(documents)

    save_segments = store.insert_segments
    clock.now.return_value = pending["a"]["deadline"]
    with monkeypatch.context() as unavailable:
        unavailable.setattr(store, "insert_segments", insert_segments)
        with pytest.raises(ExceptionGroup) as failure:
            backend_fc.handler(event, None)
        storage_errors, other_errors = failure.value.split(OSError)
        assert storage_errors is not None and other_errors is None
    waiting = inbox.get(pending["a"]["_id"])
    assert waiting == pending["a"] | {"deadline": clock.now.return_value + timedelta(minutes=5)}
    assert inbox.get(pending["b"]["_id"])["status"] == "SUCCEEDED"
    assert store.video("v")["status"] == "TRANSCODING_PARTLY_COMPLETE"
    assert store.get("transcode", "a")["status"] == "TRANSCODING"
    assert store.file_by_key(submitted["a"]["payloadSnapshot"]["playlistKey"]) is None
    assert len(store.rows["file"]) == len(store.rows["tsFile"]) == 1

    restart()
    clock.now.return_value = waiting["deadline"]
    assert backend_fc.handler(event, None) == {
        "rawRecovered": 0, "rawConsumed": 0, "cloudScanned": 1, "callbacksScanned": 0,
    }
    assert store.video("v")["status"] == "READY"
    for lane, row in pending.items():
        done = inbox.get(row["_id"])
        assert done["status"] == "SUCCEEDED" and done["attemptCount"] == row["attemptCount"] == 1
        assert done["attemptId"] == row["attemptId"] and done["resultManifestKey"] == row["resultManifestKey"]
        rendition = store.get("transcode", lane)
        assert rendition["status"] == "FINISHED" and rendition["m3u8Content"] == PLAYLIST
        assert rendition["m3u8Key"] == row["payloadSnapshot"]["playlistKey"]
        assert len(rendition["tsFileIds"]) == 1
        segment = store.get("tsFile", rendition["tsFileIds"][0])
        assert segment["key"] == row["payloadSnapshot"]["outputDir"] + "/s.ts"
    assert len(store.rows["file"]) == len(store.rows["tsFile"]) == 2
    before = deepcopy((inbox.rows, store.rows))
    for row in submitted.values():
        assert callback(row) == callback(row, "FAILED") == 200
    assert backend_fc.handler(event, None)["cloudScanned"] == 0
    assert (inbox.rows, store.rows) == before
    assert send.call_count == 2
    lookup.assert_not_called()
