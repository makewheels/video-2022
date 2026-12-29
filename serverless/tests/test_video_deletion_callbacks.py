"""Exercise the legacy deletion endpoint and write ordering against isolated MongoDB."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from bson import ObjectId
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
from video_serverless.adapters.s3_storage import NoSuchKey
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


def _callback_stack(db):
    clock = Mock(return_value=datetime(2026, 12, 4, tzinfo=UTC))
    objects, ids = Mock(), Mock()
    media = MongoCloudMedia(database_provider=lambda: db, ids=ids, clock=clock, timezone=UTC,
                            access_base_url="https://example.invalid/", registration=Mock())
    submissions = CloudTaskSubmission(MongoCloudTaskInbox(lambda: db), media, Mock(), objects, clock, Mock(),
                                      "bucket", "endpoint", "https://example.invalid/callback",
                                      lambda size: "a" * size, lambda: 0)
    legacy = CloudTaskCallback(MongoCloudTaskCallbacks(db), objects, objects.manifest, ids, clock,
                               Mock(), Mock())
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
