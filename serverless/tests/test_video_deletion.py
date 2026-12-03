"""Exercise the legacy deletion endpoint and write ordering against isolated MongoDB."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from bson import ObjectId
from oss2.exceptions import NoSuchKey
from starlette.testclient import TestClient
from test_playlist_crud import mongo as mongo
from test_user_mongo_reads import golden_document
from test_watch_info import Urls

from video_serverless.adapters.mongo_cloud_task_callback import MongoCloudTaskCallbacks
from video_serverless.adapters.mongo_cloud_tasks import MongoCloudMedia, MongoCloudTaskInbox
from video_serverless.adapters.mongo_file_uploads import MongoUploadFiles
from video_serverless.adapters.mongo_local_covers import MongoLocalCovers
from video_serverless.adapters.mongo_raw_file_completion import MongoRawFileCompletion
from video_serverless.adapters.mongo_video_deletion import MongoVideoDeletion
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CloudTaskSubmission
from video_serverless.business.file_uploads import FileUploads, UploadFileError
from video_serverless.business.local_covers import LocalCoverError, LocalCovers
from video_serverless.business.raw_file_completion import RawCompletionRequests, RawFileCompletion
from video_serverless.cloud_task_callback_application import CloudTaskCallbackApplication
from video_serverless.ports.file_uploads import UploadedObject
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.video_admin_application import DELETE

_VIDEO_COLLECTIONS = (
    "playItem", "watchLog", "heartbeat", "progress", "transcode", "fcTask",
    "cloudTaskInbox", "comment", "video_like", "shareLink",
)
_PLAYLIST = "transcode/lane/lane.m3u8"
_SEGMENT = "transcode/lane/segment.ts"
_SIDECAR = "transcode/lane/result.json"
_FC_SIDECAR = "cover/attempts/current/result.json"
_PROBE_SIDECAR = "probe/attempts/current/result.json"
_UNRELATED = "transcode/lane/notes.txt"


class Bucket:
    def __init__(self):
        self.keys = {_PLAYLIST, _SEGMENT, _SIDECAR, _FC_SIDECAR, _PROBE_SIDECAR, _UNRELATED, "cover", "raw"}
        self.calls = []
        self.fail = {}

    def object_exists(self, key):
        self.calls.append(("exists", key))
        if error := self.fail.get(("exists", key)):
            raise error
        return key in self.keys

    def delete_object(self, key):
        self.calls.append(("delete", key))
        if error := self.fail.get(("delete", key)):
            if isinstance(error, NoSuchKey):
                self.keys.remove(key)
            raise error
        self.keys.remove(key)


@pytest.fixture
def deletion(mongo):
    db = mongo.client[f"cascade_{ObjectId()}"]
    try:
        db.user.insert_many([golden_document() | {"_id": name, "token": name} for name in ("owner", "other")])
        key, raw_id, cover_file_id, cover_id, segment_id, comment_id = (ObjectId() for _ in range(6))
        video_id = str(key)
        db.video.insert_many([
            {"_id": key, "uploaderId": "owner", "ownerId": "other", "rawFileId": str(raw_id),
             "coverId": str(cover_id), "transcodeIds": ["shared-transcode"]},
            {"_id": "keep", "uploaderId": "owner"},
        ])
        db.playlist.insert_one({"ownerId": "other", "deleted": True, "extra": 7,
                                "videoList": [{"videoId": vid} for vid in (video_id, "keep", video_id)]})
        db.subscription.insert_one({"userId": "other", "channelUserId": "owner"})
        for name in _VIDEO_COLLECTIONS:
            db[name].insert_many([{"videoId": video_id}, {"videoId": "keep"}])
        db.playItem.update_one({"videoId": video_id}, {"$set": {"isDelete": True, "owner": "other"}})
        db.transcode.update_one(
            {"videoId": video_id}, {"$set": {"tsFileIds": [str(segment_id)], "m3u8Key": _PLAYLIST}})
        db.transcode.update_one({"videoId": "keep"}, {"$set": {"tsFileIds": ["shared-segment"]}})
        db.transcode.insert_one({"_id": "shared-transcode", "videoId": "keep"})
        db.tsFile.insert_many([{"_id": segment_id, "key": _SEGMENT, "videoId": video_id},
                               {"_id": "shared-segment", "videoId": "keep"}])
        db.fcTask.update_one({"videoId": video_id}, {"$set": {"payloadSnapshot.outputDir": "cover/attempts/current"}})
        db.cloudTaskInbox.update_one(
            {"videoId": video_id}, {"$set": {"payloadSnapshot.outputDir": "probe/attempts/current"}})
        db.cloudTaskInbox.insert_one({"videoId": video_id, "payloadSnapshot": {"outputDir": "transcode/lane"}})
        db.file.insert_many([{"_id": raw_id, "key": "raw", "md5": "digest"},
                             {"_id": cover_file_id, "key": "cover"}, {"_id": "keep-file", "videoId": video_id}])
        db.cover.insert_one({"_id": cover_id, "fileId": str(cover_file_id), "key": "cover"})
        db.comment.insert_one({"_id": comment_id, "videoId": video_id, "parentId": "parent"})
        db.comment_like.insert_many([
            {"commentId": str(comment_id)}, {"commentId": "keep-comment", "videoId": video_id},
        ])

        urls = Urls()
        urls.bucket = Bucket()
        app = build_backend_application(lambda: db, urls, profile="prod", local_clock=datetime.now,
                                        display_timezone=UTC, worker=1, datacenter=1, video_admin=True)
        with TestClient(create_user_asgi(app)) as client:
            yield client, db, video_id, raw_id, urls.bucket
    finally:
        mongo.client.drop_database(db.name)


def _delete(client, video_id, user="owner"):
    headers = {"token": user} if user is not None else {}
    return client.get(DELETE, params={"videoId": video_id}, headers=headers)


def test_removes_video_owned_rows_and_references(deletion, monkeypatch):
    client, db, video_id, _, bucket = deletion
    snapshot, apply = MongoVideoDeletion.snapshot, MongoVideoDeletion.apply
    order = []

    def record_snapshot(store, video_id, video):
        order.append(Step.SNAPSHOT)
        return snapshot(store, video_id, video)

    def record_write(store, step, snapshot):
        order.append(step)
        apply(store, step, snapshot)

    monkeypatch.setattr(MongoVideoDeletion, "snapshot", record_snapshot)
    monkeypatch.setattr(MongoVideoDeletion, "apply", record_write)
    assert _delete(client, video_id).json() == {"code": 0, "data": None, "message": "success"}
    assert bucket.keys == {_UNRELATED}
    assert bucket.calls == [(operation, key)
                            for key in (_PLAYLIST, _SIDECAR, _SEGMENT, _FC_SIDECAR, _PROBE_SIDECAR, "cover", "raw")
                            for operation in ("exists", "delete")]
    assert order == [
        Step.SNAPSHOT, Step.PLAY_ITEMS, Step.PLAYLIST_REFERENCES, Step.WATCH_LOGS, Step.HEARTBEATS, Step.PROGRESS,
        Step.SEGMENTS, Step.TRANSCODES, Step.LEGACY_TASKS, Step.CLOUD_TASKS, Step.COVER_FILE, Step.COVER,
        Step.RAW_FILE, Step.COMMENT_LIKES, Step.COMMENTS, Step.VIDEO_LIKES, Step.SHARE_LINKS, Step.VIDEO,
    ]
    assert _delete(client, video_id).json()["code"] == 22
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert db.videoDeletionJournal.count_documents({}) == 1
    assert journal["status"] == "completed" and journal["currentStep"] is None
    assert [row["step"] for row in journal["steps"]] == [
        Step.PLAY_ITEMS, Step.PLAYLIST_REFERENCES, Step.WATCH_LOGS, Step.HEARTBEATS, Step.PROGRESS,
        Step.SEGMENTS, Step.TRANSCODE_OBJECTS, Step.TRANSCODES, Step.TASK_OBJECTS, Step.LEGACY_TASKS,
        Step.CLOUD_TASKS, Step.COVER_OBJECT, Step.COVER_FILE, Step.COVER, Step.RAW_OBJECT, Step.RAW_FILE,
        Step.COMMENT_LIKES, Step.COMMENTS, Step.VIDEO_LIKES, Step.SHARE_LINKS, Step.VIDEO,
    ]
    assert {row["status"] for row in journal["steps"]} == {"completed"}
    assert db.video.find_one()["_id"] == "keep"
    for name in _VIDEO_COLLECTIONS:
        assert set(row["videoId"] for row in db[name].find()) == {"keep"}, name
    assert db.transcode.find_one({"_id": "shared-transcode"})
    assert db.tsFile.distinct("_id") == ["shared-segment"]
    assert db.cover.count_documents({}) == 0
    assert db.file.distinct("_id") == ["keep-file"]
    assert db.comment_like.distinct("commentId") == ["keep-comment"]
    playlist = db.playlist.find_one()
    assert playlist["videoList"] == [{"videoId": "keep"}]
    assert playlist["ownerId"] == "other" and playlist["deleted"] is True and playlist["extra"] == 7
    assert db.subscription.find_one({"userId": "other", "channelUserId": "owner"})


def test_snapshot_is_readable_before_first_write_and_survives_deletion(deletion, monkeypatch):
    client, db, video_id, raw_id, bucket = deletion
    apply = MongoVideoDeletion.apply
    expected_ids = {
        name: {str(row["_id"]) for row in db[name].find({"videoId": video_id})}
        for name in (*_VIDEO_COLLECTIONS, "tsFile")
    }
    expected_ids.update({
        "video": {video_id},
        "file": {str(row["_id"]) for row in db.file.find({"_id": {"$ne": "keep-file"}})},
        "cover": {str(db.cover.find_one()["_id"])},
        "playlist": {str(db.playlist.find_one()["_id"])},
        "comment_like": {str(db.comment_like.find_one({"commentId": {"$ne": "keep-comment"}})["_id"])},
    })
    snapshots = []

    def check_snapshot(store, step, snapshot):
        if step is Step.PLAY_ITEMS:
            row = db.videoDeletionJournal.find_one({"videoId": video_id})
            assert row["status"] == "running" and row["currentStep"] == Step.PLAY_ITEMS
            assert row["steps"] == [] and bucket.calls == []
            assert db.playItem.find_one({"videoId": video_id})
            snapshots.append(row["snapshot"])
        apply(store, step, snapshot)

    monkeypatch.setattr(MongoVideoDeletion, "apply", check_snapshot)
    assert _delete(client, video_id).json()["code"] == 0
    snapshot, = snapshots
    assert db.videoDeletionJournal.find_one({"videoId": video_id})["snapshot"] == snapshot
    assert {name: set(ids) for name, ids in snapshot["documentIds"].items()} == expected_ids
    assert {row["step"]: row["keys"] for row in snapshot["objectKeys"]} == {
        Step.TRANSCODE_OBJECTS: [_PLAYLIST, _SIDECAR, _SEGMENT],
        Step.TASK_OBJECTS: [_FC_SIDECAR, _PROBE_SIDECAR, _SIDECAR],
        Step.COVER_OBJECT: ["cover"],
        Step.RAW_OBJECT: ["raw"],
    }
    assert snapshot["rawReference"] == {
        "fileId": str(raw_id), "key": "raw", "sharedRecord": False, "sharedObject": False,
    }


def test_cross_user_and_anonymous_cannot_start_snapshot(deletion, monkeypatch):
    client, db, video_id, _, bucket = deletion
    before = {name: list(db[name].find()) for name in db.list_collection_names()}

    def snapshot(*args):
        pytest.fail("Unauthorized request entered the cascade")

    monkeypatch.setattr(MongoVideoDeletion, "snapshot", snapshot)
    assert _delete(client, video_id, None).status_code == 401
    assert _delete(client, video_id, "other").json()["code"] == 23
    assert {name: list(db[name].find()) for name in before} == before
    assert bucket.calls == []


@pytest.mark.parametrize("method", ["snapshot", "start_journal"])
def test_snapshot_failure_leaves_all_records_unchanged(deletion, monkeypatch, method):
    client, db, video_id, _, bucket = deletion
    before = {name: list(db[name].find()) for name in db.list_collection_names()}

    def snapshot(*args):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(MongoVideoDeletion, method, snapshot)
    result = _delete(client, video_id).json()
    assert result == {"code": 1, "message": "删除视频失败", "data": {"failedStep": "snapshot"}}
    assert {name: list(db[name].find()) for name in before} == before
    assert db.videoDeletionJournal.count_documents({}) == 0
    assert bucket.calls == []


@pytest.mark.parametrize("after_write", [False, True])
def test_cascade_stops_at_fatal_step_and_owner_can_retry(deletion, monkeypatch, after_write):
    client, db, video_id, _, _ = deletion
    apply = MongoVideoDeletion.apply

    def fail_comment_likes(store, step, snapshot):
        if step is not Step.COMMENT_LIKES or after_write:
            apply(store, step, snapshot)
        if step is Step.COMMENT_LIKES:
            raise RuntimeError("internal detail")

    with monkeypatch.context() as patch:
        patch.setattr(MongoVideoDeletion, "apply", fail_comment_likes)
        result = _delete(client, video_id).json()

    assert result == {"code": 1, "message": "删除视频失败", "data": {"failedStep": "comment_like"}}
    for name in ("playItem", "watchLog", "heartbeat", "progress", "transcode", "fcTask", "cloudTaskInbox"):
        assert not db[name].find_one({"videoId": video_id}), name
    assert db.cover.count_documents({}) == 0
    assert db.file.distinct("_id") == ["keep-file"]
    for name in ("comment", "video_like", "shareLink"):
        assert db[name].find_one({"videoId": video_id}), name
    assert bool(db.comment_like.find_one({"commentId": {"$ne": "keep-comment"}})) is not after_write
    assert db.video.find_one({"_id": ObjectId(video_id)})
    failed = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert failed["status"] == "failed" and failed["failedStep"] == Step.COMMENT_LIKES
    assert failed["steps"][-2:] == [
        {"step": Step.RAW_FILE, "status": "completed"}, {"step": Step.COMMENT_LIKES, "status": "failed"},
    ]
    assert "internal detail" not in repr(failed)
    assert failed["snapshot"]["documentIds"]["file"]
    assert _delete(client, video_id).json()["code"] == 0
    retry = db.videoDeletionJournal.find_one({"videoId": video_id, "status": "completed"})
    assert retry["snapshot"]["documentIds"]["file"] == []
    assert db.videoDeletionJournal.find_one({"_id": failed["_id"]}) == failed


def test_step_with_unrecorded_result_stays_identifiable(deletion, monkeypatch):
    client, db, video_id, _, _ = deletion
    record = MongoVideoDeletion.record_step

    def fail_recording_result(store, attempt_id, result, **kwargs):
        if result.step is Step.PLAY_ITEMS:
            raise RuntimeError("internal detail")
        record(store, attempt_id, result, **kwargs)

    monkeypatch.setattr(MongoVideoDeletion, "record_step", fail_recording_result)
    assert _delete(client, video_id).json()["data"] == {"failedStep": Step.PLAY_ITEMS}
    assert not db.playItem.find_one({"videoId": video_id})
    assert db.playlist.find_one({"videoList.videoId": video_id})
    row = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert row["status"] == "running" and row["currentStep"] == Step.PLAY_ITEMS and row["steps"] == []
    assert row["snapshot"]["documentIds"]["playItem"]


@pytest.mark.parametrize("failure", [Step.HEARTBEATS, Step.PROGRESS])
def test_heartbeat_and_progress_failure_is_best_effort(deletion, monkeypatch, caplog, failure):
    client, db, video_id, _, _ = deletion
    apply = MongoVideoDeletion.apply

    def fail_before_write(store, step, snapshot):
        if step is failure:
            raise RuntimeError("internal detail")
        apply(store, step, snapshot)

    monkeypatch.setattr(MongoVideoDeletion, "apply", fail_before_write)
    assert _delete(client, video_id).json()["code"] == 0
    assert not db.video.find_one({"_id": ObjectId(video_id)})
    assert bool(db.heartbeat.find_one({"videoId": video_id})) is (failure is Step.HEARTBEATS)
    assert db.progress.find_one({"videoId": video_id})
    assert f"after {failure.value} failed" in caplog.text
    assert "internal detail" not in caplog.text
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "partial" and "failedStep" not in journal
    outcomes = {row["step"]: row for row in journal["steps"]}
    assert outcomes[failure]["status"] == "failed"
    if failure is Step.HEARTBEATS:
        assert outcomes[Step.PROGRESS] == {"step": Step.PROGRESS, "status": "skipped", "reason": "heartbeat_failed"}


@pytest.mark.parametrize("reference,eligible,keep_row", [
    ("same-md5-missing-deleted", False, False),
    ("same-md5-deleted", True, False),
    ("same-md5-other-video", False, False),
    ("same-key-other-video", False, False),
    ("same-file-id", False, True),
    ("deleted-linked-file", False, False),
    ("missing-md5", True, False),
])
def test_raw_snapshot_and_shared_reference_protection(deletion, reference, eligible, keep_row):
    client, db, video_id, raw_id, bucket = deletion
    if reference == "same-file-id":
        db.video.update_one({"_id": "keep"}, {"$set": {"rawFileId": str(raw_id)}})
    elif reference == "missing-md5":
        db.file.update_one({"_id": raw_id}, {"$unset": {"md5": ""}})
        db.file.insert_one({"_id": "another-raw", "md5": None})
    else:
        row = {"_id": "another-raw", "md5": "digest", "key": "different"}
        row.update({
            "same-md5-deleted": {"deleted": True},
            "same-md5-other-video": {"deleted": False, "videoId": "keep"},
            "same-key-other-video": {"md5": "other", "key": "raw", "videoId": "keep"},
            "deleted-linked-file": {"deleted": True, "hasLink": True, "linkFileKey": "raw", "videoId": "keep"},
        }.get(reference, {}))
        db.file.insert_one(row)
        if row.get("videoId"):
            db.video.update_one({"_id": "keep"}, {"$set": {"rawFileId": row["_id"]}})

    store = MongoVideoDeletion(lambda: db, lambda: datetime.now(UTC))
    snapshot = store.snapshot(video_id, store.find_video(video_id))
    assert snapshot.transcode_keys == (_PLAYLIST, _SIDECAR, _SEGMENT)
    assert snapshot.cover_key == "cover"
    assert snapshot.raw_md5 == (None if reference == "missing-md5" else "digest")
    assert snapshot.shared_raw_object is not eligible
    assert snapshot.raw_object_key == ("raw" if eligible else None)
    assert _delete(client, video_id).json()["code"] == 0
    assert (("exists", "raw") in bucket.calls) is eligible
    assert ("raw" not in bucket.keys) is eligible
    assert bool(db.file.find_one({"_id": raw_id})) is keep_row
    if reference != "same-file-id":
        assert db.file.find_one({"_id": "another-raw"})


def test_linked_video_keeps_shared_transcode_cover_and_original(deletion):
    client, db, video_id, raw_id, bucket = deletion
    video = db.video.find_one({"_id": ObjectId(video_id)})
    lane = db.transcode.find_one({"videoId": video_id})
    db.file.insert_one({"_id": "linked-file", "deleted": True, "hasLink": True, "linkFileKey": "raw"})
    db.video.update_one({"_id": "keep"}, {"$set": {
        "rawFileId": "linked-file", "coverId": video["coverId"], "transcodeIds": [str(lane["_id"])],
    }})
    db.fcTask.update_one({"videoId": video_id}, {"$set": {"refId": video["coverId"]}})

    assert _delete(client, video_id).json()["code"] == 0
    assert db.transcode.find_one({"_id": lane["_id"]})
    assert db.tsFile.find_one({"key": _SEGMENT})
    assert db.cover.find_one({"key": "cover"}) and db.file.find_one({"key": "cover"})
    assert not db.file.find_one({"_id": raw_id})
    assert bucket.keys == {_PLAYLIST, _SEGMENT, _SIDECAR, _FC_SIDECAR, "cover", "raw", _UNRELATED}
    assert bucket.calls == [("exists", _PROBE_SIDECAR), ("delete", _PROBE_SIDECAR)]


def test_raw_reference_added_after_snapshot_is_rechecked(deletion, monkeypatch):
    client, db, video_id, raw_id, bucket = deletion
    apply = MongoVideoDeletion.apply

    def apply_with_new_reference(store, step, snapshot):
        apply(store, step, snapshot)
        if step is Step.COVER:
            db.video.update_one({"_id": "keep"}, {"$set": {"rawFileId": str(raw_id)}})

    monkeypatch.setattr(MongoVideoDeletion, "apply", apply_with_new_reference)
    assert _delete(client, video_id).json()["code"] == 0
    assert db.file.find_one({"_id": raw_id})
    assert "raw" in bucket.keys and ("exists", "raw") not in bucket.calls
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "completed"
    assert journal["snapshot"]["rawReference"]["sharedRecord"] is False
    assert str(raw_id) in journal["snapshot"]["documentIds"]["file"]
    assert [row for row in journal["steps"] if row["status"] == "skipped"] == [
        {"step": Step.RAW_OBJECT, "status": "skipped", "reason": "shared_raw_object"},
        {"step": Step.RAW_FILE, "status": "skipped", "reason": "shared_raw_record"},
    ]


def test_segment_referenced_by_another_lane_remains(deletion):
    client, db, video_id, _, bucket = deletion
    lane = db.transcode.find_one({"videoId": video_id})
    db.transcode.update_one({"_id": "shared-transcode"}, {"$set": {"tsFileIds": lane["tsFileIds"]}})
    assert _delete(client, video_id).json()["code"] == 0
    assert db.tsFile.find_one({"key": _SEGMENT})
    assert bucket.keys == {_SEGMENT, _UNRELATED}


def test_object_failures_log_each_residual_and_keep_cascade_running(deletion, caplog):
    client, db, video_id, _, bucket = deletion
    bucket.fail[("delete", _PLAYLIST)] = RuntimeError("private SDK detail")
    bucket.fail[("exists", "cover")] = RuntimeError("private SDK detail")
    assert _delete(client, video_id).json()["code"] == 0
    assert bucket.keys == {_PLAYLIST, "cover", _UNRELATED}
    assert not db.video.find_one({"_id": ObjectId(video_id)})
    assert not db.transcode.find_one({"videoId": video_id}) and not db.cover.find_one({"key": "cover"})
    assert f"videoId={video_id} step=oss.transcode key={_PLAYLIST!r}" in caplog.text
    assert f"videoId={video_id} step=oss.cover key='cover'" in caplog.text
    assert "private SDK detail" not in caplog.text
    assert bucket.calls.count(("delete", _PLAYLIST)) == 1
    assert ("delete", "cover") not in bucket.calls
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "partial"
    assert [row for row in journal["steps"] if row["status"] == "failed"] == [
        {"step": Step.TRANSCODE_OBJECTS, "status": "failed", "failedKeys": [_PLAYLIST]},
        {"step": Step.COVER_OBJECT, "status": "failed", "failedKeys": ["cover"]},
    ]
    assert "private SDK detail" not in repr(journal)


def test_missing_objects_and_disappearing_key_are_success(deletion, caplog):
    client, db, video_id, _, bucket = deletion
    bucket.keys.remove(_SEGMENT)
    bucket.fail[("delete", "raw")] = NoSuchKey(404, {}, b"", {})
    assert _delete(client, video_id).json()["code"] == 0
    assert bucket.keys == {_UNRELATED}
    assert ("exists", _SEGMENT) in bucket.calls and ("delete", _SEGMENT) not in bucket.calls
    assert not db.video.find_one({"_id": ObjectId(video_id)})
    assert "left an OSS object" not in caplog.text


def _callback_stack(db):
    clock = Mock(return_value=datetime(2026, 12, 4, tzinfo=UTC))
    objects, ids = Mock(), Mock()
    media = MongoCloudMedia(lambda: db, ids, clock, UTC, "https://example.invalid/")
    submissions = CloudTaskSubmission(MongoCloudTaskInbox(lambda: db), media, Mock(), objects, clock, Mock(),
                                      "bucket", "endpoint", "https://example.invalid/callback",
                                      lambda size: "a" * size, lambda: 0)
    legacy = CloudTaskCallback(MongoCloudTaskCallbacks(db), objects, objects.manifest, ids, clock,
                               Mock(), Mock(), Mock())
    return CloudTaskCallbackApplication(legacy, submissions), objects, clock


@pytest.mark.parametrize("collection", ["fcTask", "cloudTaskInbox"])
def test_deleted_video_discards_old_current_and_repeated_callbacks(deletion, collection):
    client, db, video_id, _, _ = deletion
    callback, objects, clock = _callback_stack(db)
    task = {"_id": "test-transcode", "videoId": video_id, "operation": "TRANSCODE", "refId": "lane",
            "attemptId": "current", "status": "SUBMITTED", "deadline": clock() - timedelta(seconds=1),
            "payloadSnapshot": {"outputDir": "out"}}
    db[collection].insert_one(task)
    current = {"taskId": task["_id"], "attemptId": "current", "status": "SUCCEEDED",
               "outputManifestKey": "out/result.json"}
    old = current | {"attemptId": "old"}
    assert _delete(client, video_id).json()["code"] == 0
    assert callback.callback(old) == callback.callback(current) == 404

    # A worker or older deployment can leave a fresh or residual task for an absent video.
    new_task = task | {"_id": "new-transcode", "attemptId": "new"}
    db[collection].insert_many([task, new_task])
    new = current | {"taskId": new_task["_id"], "attemptId": "new"}
    before = list(db[collection].find({"videoId": video_id}))
    assert callback.callback(old) == 200
    assert callback.callback(new) == callback.callback(new) == 200
    assert callback.callback(new | {"status": "FAILED"}) == 200
    assert list(db[collection].find({"videoId": video_id})) == before
    assert not db.video.find_one({"_id": ObjectId(video_id)})
    assert not db.transcode.find_one({"videoId": video_id})
    assert not objects.mock_calls


@pytest.mark.parametrize("when", ["during-cascade", "during-manifest", "after-lane"])
def test_probe_callback_cannot_allocate_lanes_once_deletion_starts(deletion, monkeypatch, when):
    client, db, video_id, _, _ = deletion
    callback, objects, clock = _callback_stack(db)
    task = {"_id": "test-probe", "videoId": video_id, "operation": "PROBE", "attemptId": "probe-attempt",
            "status": "SUBMITTED", "deadline": clock() - timedelta(seconds=1),
            "outputBaseDir": "video/probe/probe-task",
            "payloadSnapshot": {"inputKey": "raw", "outputDir": "probe/attempts/current"}}
    db.cloudTaskInbox.insert_many([task, {"_id": "cover-allocation-" + video_id}])
    payload = {"taskId": task["_id"], "attemptId": task["attemptId"], "status": "SUCCEEDED",
               "outputManifestKey": "probe/attempts/current/result.json"}

    def complete_probe(_key):
        processing = callback.submissions.inbox.get(task["_id"])
        assert processing["status"] == "PROCESSING"
        assert processing["deadline"] == clock() + timedelta(minutes=5)
        assert _delete(client, video_id).json()["code"] == 0
        return {"schemaVersion": 1, "taskId": task["_id"], "attemptId": task["attemptId"], "operation": "PROBE",
                "mediaInfo": {"displayWidth": 1920, "displayHeight": 1080}}

    if when == "during-manifest":
        objects.manifest.side_effect = complete_probe
        assert callback.callback(payload) == 200
        objects.manifest.assert_called_once_with(payload["outputManifestKey"])
    elif when == "after-lane":
        objects.manifest.return_value = {"schemaVersion": 1, "taskId": task["_id"], "attemptId": task["attemptId"],
                                         "operation": "PROBE", "mediaInfo": {"displayWidth": 1920,
                                                                             "displayHeight": 1080}}
        prepare_lane = callback.submissions.media.prepare_lane
        lanes = []

        def delete_after_first_lane(vid, record):
            prepared = prepare_lane(vid, record)
            if prepared:
                lanes.append(record["_id"])
                assert _delete(client, video_id).json()["code"] == 0
            return prepared

        monkeypatch.setattr(callback.submissions.media, "prepare_lane", delete_after_first_lane)
        assert callback.callback(payload) == 200
        assert lanes == [f"tr_fc_{video_id}_720p"]
        journal = db.videoDeletionJournal.find_one({"videoId": video_id})
        assert lanes[0] in journal["snapshot"]["documentIds"]["transcode"]
    else:
        apply = MongoVideoDeletion.apply

        def deliver_after_fence(store, step, snapshot):
            if step is Step.PLAY_ITEMS:
                assert callback.callback(payload) == 200
            apply(store, step, snapshot)

        monkeypatch.setattr(MongoVideoDeletion, "apply", deliver_after_fence)
        assert _delete(client, video_id).json()["code"] == 0
        objects.manifest.assert_not_called()

    assert callback.callback(payload) == 404
    callback.submissions.client.submit.assert_not_called()
    assert not db.cloudTaskInbox.find_one({"videoId": video_id})
    assert not db.cloudTaskInbox.find_one({"_id": "cover-allocation-" + video_id})
    assert not db.transcode.find_one({"videoId": video_id})
    assert not db.video.find_one({"_id": ObjectId(video_id)})


@pytest.mark.parametrize("object_removed", [False, True])
def test_file_upload_finish_cannot_restore_file_deleted_during_metadata_lookup(deletion, object_removed):
    client, db, video_id, file_id, _ = deletion
    db.file.update_one({"_id": file_id}, {"$set": {"uploaderId": "owner"}})

    def metadata(key):
        assert key == "raw"
        assert _delete(client, video_id).json()["code"] == 0
        if object_removed:
            raise NoSuchKey(404, {}, b"", {})
        return UploadedObject(123, "fixture-etag", datetime.now(UTC))

    objects = Mock(metadata=Mock(side_effect=metadata))
    uploads = FileUploads(MongoUploadFiles(lambda: db), objects)
    uploads.finish("owner", str(file_id))
    assert not db.file.find_one({"_id": file_id})
    with pytest.raises(UploadFileError) as missing:
        uploads.finish("owner", str(file_id))
    assert missing.value.code == 31
    objects.metadata.assert_called_once_with("raw")


def test_raw_upload_worker_ignores_deletion_during_md5_and_repeated_delivery(deletion):
    client, db, video_id, file_id, _ = deletion
    db.file.update_one({"_id": file_id}, {"$set": {"fileStatus": "READY"}})
    store, queue, tasks = MongoRawFileCompletion(lambda: db), Mock(), Mock()
    request = RawCompletionRequests(store, queue)
    request.accept(video_id)
    queue.submit.assert_called_once_with(video_id)

    def digest(key):
        assert key == "raw"
        assert _delete(client, video_id).json()["code"] == 0
        return "digest"

    objects = Mock(md5=Mock(side_effect=digest))
    worker = RawFileCompletion(store, objects, tasks, lambda: datetime.now(UTC))
    worker.process(video_id)
    worker.process(video_id)
    with pytest.raises(UploadFileError) as missing:
        request.accept(video_id)
    assert missing.value.code == 22
    objects.md5.assert_called_once_with("raw")
    assert not tasks.mock_calls
    assert not db.file.find_one({"_id": file_id})
    assert not db.video.find_one({"_id": ObjectId(video_id)})


def test_local_cover_finish_cannot_restore_deleted_cover(deletion, monkeypatch):
    client, db, video_id, _, _ = deletion
    cover = db.cover.find_one()
    db.cover.update_one({"_id": cover["_id"]}, {"$set": {"videoId": video_id}})
    covers = LocalCovers(MongoLocalCovers(lambda: db), Mock(), Mock(), lambda: datetime.now(UTC), UTC, "")
    authorize = LocalCovers._owned

    def delete_after_authorization(service, vid, owner):
        authorize(service, vid, owner)
        assert _delete(client, video_id).json()["code"] == 0

    monkeypatch.setattr(LocalCovers, "_owned", delete_after_authorization)
    covers.finish("owner", str(cover["_id"]))
    with pytest.raises(LocalCoverError) as missing:
        covers.finish("owner", str(cover["_id"]))
    assert missing.value.code == 41
    assert not db.cover.find_one({"_id": cover["_id"]})
    assert not db.file.find_one({"_id": ObjectId(cover["fileId"])})
    assert not db.video.find_one({"_id": ObjectId(video_id)})
