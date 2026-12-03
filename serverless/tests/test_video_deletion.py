"""Exercise the legacy deletion endpoint and write ordering against isolated MongoDB."""

from datetime import UTC, datetime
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
from video_serverless.adapters.mongo_video_deletion import MongoVideoDeletion, MongoVideoDeletionJournal
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CloudTaskSubmission
from video_serverless.business.file_uploads import FileUploads
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, CloudTaskCallbackApplication
from video_serverless.local_output_bootstrap import build_local_scan_application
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
        def clock():
            return datetime.now(UTC)

        objects = Mock()
        objects.manifest.side_effect = AssertionError("Deleted tasks must not load manifests")
        legacy = CloudTaskCallback(MongoCloudTaskCallbacks(db), objects, objects.manifest, Mock(), clock,
                                   Mock(), Mock(), Mock())
        media = MongoCloudMedia(lambda: db, Mock(), clock, UTC, "")
        submissions = CloudTaskSubmission(MongoCloudTaskInbox(lambda: db), media, Mock(), objects, clock,
                                          Mock(), "", "", "", lambda size: "a" * size, lambda: 0)
        callback = CloudTaskCallbackApplication(legacy, submissions, "test-callback")
        app = build_backend_application(lambda: db, urls, profile="prod", local_clock=datetime.now,
                                        display_timezone=UTC, worker=1, datacenter=1, video_admin=True,
                                        cloud_callback=callback)
        with TestClient(create_user_asgi(app)) as client:
            yield client, db, video_id, raw_id, urls.bucket
    finally:
        mongo.client.drop_database(db.name)


def _delete(client, video_id, user="owner"):
    headers = {"token": user} if user is not None else {}
    return client.get(DELETE, params={"videoId": video_id}, headers=headers)


@pytest.mark.parametrize("collection", ["fcTask", "cloudTaskInbox"])
@pytest.mark.parametrize("attempt", ["previous", "current"])
def test_deleted_cloud_task_acknowledges_old_current_and_repeated_callbacks(deletion, monkeypatch, collection, attempt):
    client, db, video_id, _, _ = deletion
    task = {"_id": "test-task", "videoId": video_id, "operation": "TRANSCODE", "attemptId": "current",
            "status": "SUBMITTED", "deadline": datetime.now(UTC), "payloadSnapshot": {"outputDir": "out"}}
    db[collection].insert_one(task)
    body = {"taskId": task["_id"], "attemptId": attempt, "status": "SUCCEEDED",
            "outputManifestKey": "out/result.json"}
    headers = {"X-Callback-Secret": "test-callback"}
    apply = MongoVideoDeletion.apply

    def apply_with_late_callback(store, step, snapshot):
        if step is Step.PLAY_ITEMS:
            assert client.post(CALLBACK_PATH, json=body, headers=headers).status_code == 200
            expected = "SUBMITTED" if attempt == "previous" else "DEAD"
            assert db[collection].find_one({"_id": task["_id"]})["status"] == expected
        apply(store, step, snapshot)

    monkeypatch.setattr(MongoVideoDeletion, "apply", apply_with_late_callback)
    assert _delete(client, video_id).json()["code"] == 0
    before = {name: list(db[name].find()) for name in (*_VIDEO_COLLECTIONS, "video", "tsFile", "file", "cover")}
    for status in ("SUCCEEDED", "SUCCEEDED", "FAILED"):
        assert client.post(CALLBACK_PATH, json=body | {"status": status}, headers=headers).status_code == 200
    assert client.post(CALLBACK_PATH, json=body | {"taskId": "unknown"}, headers=headers).status_code == 404
    assert before == {name: list(db[name].find()) for name in before}


def test_cloud_task_created_after_deletion_is_discarded(deletion):
    client, db, video_id, _, _ = deletion
    assert _delete(client, video_id).json()["code"] == 0
    task = {"_id": "new-task", "videoId": video_id, "operation": "PROBE", "attemptId": "new",
            "status": "SUBMITTED", "deadline": datetime.now(UTC)}
    inbox = MongoCloudTaskInbox(lambda: db)
    assert inbox.create(task) is None
    assert inbox.get(task["_id"]) is None

    # A producer outside the current inbox can still leave behind an orphaned task.
    db.cloudTaskInbox.insert_one(task)
    body = {"taskId": task["_id"], "attemptId": "new", "status": "FAILED"}
    for _ in range(2):
        response = client.post(CALLBACK_PATH, json=body, headers={"X-Callback-Secret": "test-callback"})
        assert response.status_code == 200
    assert inbox.get(task["_id"])["status"] == "DEAD"
    assert db.video.find_one({"_id": ObjectId(video_id)}) is None


def test_local_scan_ignores_deleted_video(deletion):
    client, db, video_id, _, bucket = deletion
    db.video.update_one({"_id": ObjectId(video_id)}, {"$set": {
        "status": "READY", "transcodeMode": "LOCAL", "transcodeIds": [],
    }})
    on_ready = Mock()
    scan = build_local_scan_application(lambda: db, bucket, Mock(), Mock(), lambda: datetime.now(UTC), on_ready)
    assert scan.scan(video_id) == {"status": "READY", "pending": {}}
    assert db.video.find_one({"_id": ObjectId(video_id)})["cloudCompletionRevision"] == 1
    assert _delete(client, video_id).json()["code"] == 0
    assert scan.scan(video_id) == {"status": None, "pending": {}}
    assert db.video.find_one({"_id": ObjectId(video_id)}) is None
    on_ready.assert_not_called()


def test_upload_callback_for_deleted_owner_leaves_shared_raw_file_unchanged(deletion):
    client, db, video_id, raw_id, _ = deletion
    db.file.update_one({"_id": raw_id}, {"$set": {"videoId": video_id, "uploaderId": "owner"}})
    db.video.update_one({"_id": "keep"}, {"$set": {"rawFileId": str(raw_id)}})
    assert _delete(client, video_id).json()["code"] == 0
    before = db.file.find_one({"_id": raw_id})
    assert before is not None
    objects = Mock()
    FileUploads(MongoUploadFiles(lambda: db), objects).finish("owner", str(raw_id))
    objects.metadata.assert_not_called()
    assert db.file.find_one({"_id": raw_id}) == before


def test_removes_video_owned_rows_and_references(deletion, monkeypatch):
    client, db, video_id, _, bucket = deletion
    snapshot, apply = MongoVideoDeletion.snapshot, MongoVideoDeletion.apply
    order = []

    def record_snapshot(store, video_id, video):
        order.append(Step.SNAPSHOT)
        return snapshot(store, video_id, video)

    def record_write(store, step, snapshot):
        if step is Step.PLAY_ITEMS:
            journal = db.videoDeletionJournal.find_one({"videoId": video_id})
            assert journal["status"] == "RUNNING"
            assert journal["events"][-1]["step"] == step.value
            assert journal["events"][-1]["outcome"] == "STARTED"
            assert db.playItem.find_one({"videoId": video_id})
            assert bucket.calls == []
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
    assert db.videoDeletionJournal.count_documents({"videoId": video_id}) == 1
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "SUCCEEDED"
    assert journal["finishTime"] >= journal["createTime"]
    plan = {row["step"]: row for row in journal["snapshot"]["steps"]}
    assert plan[Step.PLAYLIST_REFERENCES]["queries"] == [{"videoList.videoId": video_id}]
    assert plan[Step.WATCH_LOGS]["queries"] == [{"videoId": video_id}]
    assert len(plan[Step.SEGMENTS]["queries"][0]["_id"]["$in"]) == 1
    assert plan[Step.TRANSCODE_OBJECTS]["keys"] == [_PLAYLIST, _SIDECAR, _SEGMENT]
    assert plan[Step.TASK_OBJECTS]["keys"] == [_FC_SIDECAR, _PROBE_SIDECAR, _SIDECAR]
    assert plan[Step.COVER_OBJECT]["keys"] == ["cover"]
    assert plan[Step.RAW_OBJECT]["keys"] == ["raw"]
    assert plan[Step.VIDEO]["queries"] == [{"_id": ObjectId(video_id), "uploaderId": "owner"}]
    assert [event["step"] for event in journal["events"] if event["outcome"] == "COMPLETED"] == list(plan)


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


def test_snapshot_failure_leaves_all_records_unchanged(deletion, monkeypatch):
    client, db, video_id, _, bucket = deletion
    before = {name: list(db[name].find()) for name in db.list_collection_names()}

    def snapshot(*args):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(MongoVideoDeletion, "snapshot", snapshot)
    result = _delete(client, video_id).json()
    assert result == {"code": 1, "message": "删除视频失败", "data": {"failedStep": "snapshot"}}
    assert {name: list(db[name].find()) for name in before} == before
    assert bucket.calls == []


def test_snapshot_persistence_failure_prevents_all_deletes(deletion, monkeypatch):
    client, db, video_id, _, bucket = deletion
    before = {name: list(db[name].find()) for name in db.list_collection_names()}

    def fail(*args):
        raise RuntimeError("private database detail")

    monkeypatch.setattr(MongoVideoDeletionJournal, "start", fail)
    assert _delete(client, video_id).json() == {
        "code": 1, "message": "删除视频失败", "data": {"failedStep": "snapshot"},
    }
    assert {name: list(db[name].find()) for name in before} == before
    assert bucket.calls == []


def test_unconfirmed_step_stays_started_when_journal_write_fails(deletion, monkeypatch):
    client, db, video_id, _, _ = deletion
    record = MongoVideoDeletionJournal.record

    def fail_completion(journal, attempt_id, event, **options):
        if event["step"] == Step.WATCH_LOGS and event["outcome"] == "COMPLETED":
            raise RuntimeError("private database detail")
        record(journal, attempt_id, event, **options)

    monkeypatch.setattr(MongoVideoDeletionJournal, "record", fail_completion)
    assert _delete(client, video_id).json() == {
        "code": 1, "message": "删除视频失败", "data": {"failedStep": "journal"},
    }
    assert not db.watchLog.find_one({"videoId": video_id})
    assert db.heartbeat.find_one({"videoId": video_id})
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "RUNNING"
    assert journal["events"][-1]["step"] == Step.WATCH_LOGS
    assert journal["events"][-1]["outcome"] == "STARTED"


def test_cascade_stops_at_fatal_step_and_owner_can_retry(deletion, monkeypatch):
    client, db, video_id, _, _ = deletion
    apply = MongoVideoDeletion.apply
    kept = db.comment.insert_one({"videoId": video_id}).inserted_id
    db.comment_like.insert_one({"commentId": str(kept)})
    removed = db.comment_like.find_one({"commentId": {"$nin": ["keep-comment", str(kept)]}})

    def fail_comment_likes(store, step, snapshot):
        if step is Step.COMMENT_LIKES:
            db.comment_like.delete_one({"_id": removed["_id"]})
            raise RuntimeError("internal detail")
        apply(store, step, snapshot)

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
    assert db.video.find_one({"_id": ObjectId(video_id)})
    assert not db.comment_like.find_one({"_id": removed["_id"]})
    assert db.comment_like.find_one({"commentId": str(kept)})
    failed = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert failed["status"] == "FAILED"
    assert failed["events"][-1]["step"] == Step.COMMENT_LIKES
    assert failed["events"][-1]["outcome"] == "FAILED"
    plan = {step["step"]: step for step in failed["snapshot"]["steps"]}
    assert {"commentId": removed["commentId"]} in plan[Step.COMMENT_LIKES]["queries"]
    assert {"commentId": str(kept)} in plan[Step.COMMENT_LIKES]["queries"]
    assert plan[Step.RAW_OBJECT]["keys"] == ["raw"]
    assert _delete(client, video_id).json()["code"] == 0
    assert db.videoDeletionJournal.find_one({"_id": failed["_id"]}) == failed
    assert db.videoDeletionJournal.count_documents({"videoId": video_id, "status": "SUCCEEDED"}) == 1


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
    assert journal["status"] == "PARTIAL"
    outcomes = {event["step"]: event["outcome"] for event in journal["events"]}
    assert outcomes[failure] == "FAILED"
    assert outcomes[Step.PROGRESS] == ("SKIPPED" if failure is Step.HEARTBEATS else "FAILED")
    assert outcomes[Step.VIDEO] == "COMPLETED"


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

    store = MongoVideoDeletion(lambda: db)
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
    assert journal["status"] == "SUCCEEDED"
    assert journal["snapshot"]["sharedRawRecord"] is False
    check, = (event for event in journal["events"] if event["outcome"] == "REFERENCES_CHECKED")
    assert check["sharedRawRecord"] and check["sharedRawObject"]


def test_raw_reference_query_failure_stops_before_raw_object_and_file(deletion, monkeypatch):
    client, db, video_id, raw_id, bucket = deletion

    def fail(*args):
        raise RuntimeError("private database detail")

    monkeypatch.setattr(MongoVideoDeletion, "refresh_raw_references", fail)
    assert _delete(client, video_id).json()["data"] == {"failedStep": Step.RAW_OBJECT.value}
    assert "raw" in bucket.keys and ("exists", "raw") not in bucket.calls
    assert db.file.find_one({"_id": raw_id})
    assert db.comment.find_one({"videoId": video_id})
    assert db.video.find_one({"_id": ObjectId(video_id)})
    journal = db.videoDeletionJournal.find_one({"videoId": video_id})
    assert journal["status"] == "FAILED"
    assert journal["events"][-1]["step"] == Step.RAW_OBJECT
    assert journal["events"][-1]["outcome"] == "FAILED"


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
    assert journal["status"] == "PARTIAL"
    assert [(event["step"], event["key"], event["operation"])
            for event in journal["events"] if event["outcome"] == "OBJECT_FAILED"] == [
        (Step.TRANSCODE_OBJECTS, _PLAYLIST, "delete"), (Step.COVER_OBJECT, "cover", "exists"),
    ]


def test_missing_objects_and_disappearing_key_are_success(deletion, caplog):
    client, db, video_id, _, bucket = deletion
    bucket.keys.remove(_SEGMENT)
    bucket.fail[("delete", "raw")] = NoSuchKey(404, {}, b"", {})
    assert _delete(client, video_id).json()["code"] == 0
    assert bucket.keys == {_UNRELATED}
    assert ("exists", _SEGMENT) in bucket.calls and ("delete", _SEGMENT) not in bucket.calls
    assert not db.video.find_one({"_id": ObjectId(video_id)})
    assert "left an OSS object" not in caplog.text
