from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from video_serverless.adapters import mongo_cloud_tasks
from video_serverless.adapters.cloud_objects import OssCloudObjects
from video_serverless.adapters.oss_output_objects import OssOutputObjects
from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CloudTaskSubmission
from video_serverless.business.local_output_registration import LocalOutputRegistration
from video_serverless.cloud_task_callback_application import CloudTaskCallbackApplication
from video_serverless.ports.local_output_registration import StoredOutput
from video_serverless.ports.video_readiness import LaneState

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PLAYLIST = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2,\ns.ts\n#EXT-X-ENDLIST"


class Store:
    def __init__(self):
        self.rows = {"fcTask": {}, "transcode": {}, "file": {}, "cover": {}, "tsFile": {},
                     "video": {"v": {"_id": "v", "transcodeIds": ["a", "b"], "status": "TRANSCODING"}}}

    def atomic(self, operation):
        before = deepcopy(self.rows)
        try:
            return operation(self)
        except Exception:
            self.rows = before
            raise

    def due(self, now, limit):
        return [deepcopy(t) for t in self.rows["fcTask"].values()
                if t.get("readyPending") or t["status"] in ("PROCESSING", "SUBMITTED", "FALLBACK_PENDING")
                and t["deadline"] <= now][:limit]

    def get(self, collection, ident):
        return deepcopy(self.rows[collection].get(ident))

    def patch(self, collection, ident, fields):
        self.rows[collection][ident].update(fields)

    def mark_fc_cover_ready(self, cover_id, fields):
        if self.rows["cover"][cover_id]["status"] != "READY":
            self.patch("cover", cover_id, fields)

    def lanes(self, ids):
        return tuple(LaneState(r["provider"], r.get("currentProvider"), r["status"])
                     for i, r in self.rows["transcode"].items() if i in ids)

    def serialize_video(self, ident):
        video = self.video(ident)
        return video is not None and not video.get("deletionStarted")

    def video(self, ident):
        return self.get("video", ident)

    def update_status(self, ident, status):
        self.patch("video", ident, {"status": status})

    def file_by_key(self, key):
        return next((f for f in self.rows["file"].values() if f["key"] == key), None)

    def save_file(self, document):
        self.rows["file"][document["_id"]] = document

    def segments(self, ident):
        return [f for f in self.rows["tsFile"].values() if f["transcodeId"] == ident]

    def segment(self, ident, index):
        return next((f for f in self.segments(ident) if f["tsIndex"] == index), None)

    def insert_segments(self, documents):
        self.rows["tsFile"].update({f["_id"]: f for f in documents})

    def save_transcode(self, doc):
        self.patch("transcode", doc["_id"], doc)


def body(ident):
    return {"taskId": ident, "attemptId": "current", "status": "SUCCEEDED", "requestId": "req",
            "outputManifestKey": ident + "/result.json"}


@pytest.fixture
def env():
    db = Store()
    manifests = {}
    for i in ("a", "b"):
        db.rows["fcTask"][i] = {"_id": i, "attemptId": "current", "operation": "TRANSCODE", "videoId": "v",
                                "refId": i, "status": "SUBMITTED", "deadline": NOW, "payloadSnapshot": {"outputDir": i}}
        db.rows["transcode"][i] = {"_id": i, "videoId": "v", "m3u8Key": i + "/p", "jobId": "job-" + i,
                                   "status": "TRANSCODING", "provider": "ALIYUN_CLOUD_FUNCTION_TRANSCODE_CPU"}
        manifests[i + "/result.json"] = {"taskId": i, "attemptId": "current", "operation": "TRANSCODE",
                                         "schemaVersion": 1, "playlistKey": i + "/p"}
    ready, logs = [], []

    def metadata(key):
        return StoredOutput(key, 3, "etag", "Standard", NOW)

    published = []
    objects = SimpleNamespace(metadata=metadata, cover_metadata=metadata, publish_cover=published.append,
                              list_outputs=lambda folder: [metadata(folder + "s.ts")],
                              read_text=lambda key: PLAYLIST, signed_playlist=lambda key: PLAYLIST, size=lambda key: 3)
    ids = iter(range(50))
    service = CloudTaskCallback(db, objects, manifests.__getitem__,
                                SimpleNamespace(long_id=lambda prefix: prefix + str(next(ids))), lambda: NOW,
                                logs.append, ready.append)
    return SimpleNamespace(app=CloudTaskCallbackApplication(service), db=db, ready=ready, logs=logs,
                           manifests=manifests, published=published)


def test_partial_then_ready_and_late_failure(env):
    app = env.app
    assert app.callback(body("a")) == 200
    assert env.db.video("v")["status"] == "TRANSCODING_PARTLY_COMPLETE"
    assert not env.ready
    assert app.callback(body("b")) == 200
    assert env.db.video("v")["status"] == "READY"
    before = deepcopy(env.db.rows)
    for status in ("FAILED", "SUCCEEDED"):
        assert app.callback(body("a") | {"status": status}) == 200
    assert env.db.rows == before
    assert env.ready == ["v"]
    assert len(before["file"]) == len(before["tsFile"]) == 2
    assert before["fcTask"]["a"]["fcRequestId"] == "req"


@pytest.mark.parametrize("sibling_status", ["TRANSCODING", "FAILED"])
def test_inbox_partial_callback_registers_only_completed_lane_once(env, monkeypatch, sibling_status):
    callbacks = env.app.callbacks
    env.db.patch("transcode", "b", {"status": sibling_status})
    session = object()
    transcodes, videos = Mock(), Mock()
    transcodes.find.side_effect = lambda *args, **kwargs: env.db.rows["transcode"].values()

    def update_video(query, change, *, session):
        env.db.patch("video", query["_id"], change["$set"])

    videos.update_one.side_effect = update_video
    monkeypatch.setattr(mongo_cloud_tasks, "with_active_video", lambda db, video_id, operation: env.db.atomic(
        lambda records: operation(session, records.video(video_id))))
    monkeypatch.setattr(mongo_cloud_tasks, "MongoCompletionRecords", lambda database, session: env.db)
    registration = LocalOutputRegistration(
        store=env.db, objects=callbacks.objects, ids=callbacks.ids, clock=callbacks.clock, warning=callbacks.audit)
    media = mongo_cloud_tasks.MongoCloudMedia(
        database_provider=Mock(), ids=callbacks.ids, clock=callbacks.clock, timezone=UTC, access_base_url="",
        registration=registration)
    media.collection = {"transcode": transcodes, "video": videos}.__getitem__
    media.active = lambda video_id: True
    media.video = env.db.video
    row = env.db.get("fcTask", "a")
    row["payloadSnapshot"]["playlistKey"] = "a/p"
    inbox = Mock(get=lambda task_id: deepcopy(row))

    def change(observed, fields):
        assert observed == row
        row.update(fields)
        return deepcopy(row)

    inbox.change.side_effect = change
    result = env.manifests["a/result.json"] | {"width": 1280, "height": 720}
    objects = Mock(manifest=Mock(return_value=result), validate_playlist=Mock(
        side_effect=lambda key, manifest: OssCloudObjects.validate_playlist(callbacks.objects, key, manifest)))
    submissions = CloudTaskSubmission(inbox=inbox, media=media, client=Mock(), objects=objects,
                                      clock=callbacks.clock, video_ready=env.ready.append, bucket="bucket",
                                      endpoint="endpoint", callback_url="", token=Mock(), jitter=Mock())
    app = CloudTaskCallbackApplication(callbacks=callbacks, submissions=submissions)
    sibling = env.db.get("transcode", "b")

    assert app.callback(body("a")) == 200
    assert row["status"] == "SUCCEEDED"
    assert env.db.video("v")["status"] == "TRANSCODING_PARTLY_COMPLETE"
    lane = env.db.get("transcode", "a")
    assert (lane["status"], lane["actualWidth"], lane["actualHeight"]) == ("FINISHED", 1280, 720)
    assert lane["m3u8Content"] == PLAYLIST
    assert [file["key"] for file in env.db.rows["file"].values()] == ["a/p"]
    assert [env.db.get("tsFile", ident)["key"] for ident in lane["tsFileIds"]] == ["a/s.ts"]
    assert len(env.db.rows["tsFile"]) == 1
    assert env.db.get("transcode", "b") == sibling
    assert videos.update_one.call_args.kwargs["session"] is session
    assert env.ready == []

    before = deepcopy((env.db.rows, row))
    assert app.callback(body("a")) == 200
    assert app.callback(body("a") | {"status": "FAILED"}) == 200
    assert (env.db.rows, row) == before
    assert inbox.change.call_count == 2
    videos.update_one.assert_called_once()
    objects.manifest.assert_called_once_with("a/result.json")
    objects.validate_playlist.assert_called_once_with("a/p", result)
    submissions.client.submit.assert_not_called()
    assert env.ready == []


def test_attempt_and_path_before_registration(env):
    before = deepcopy(env.db.rows)
    assert env.app.callback(body("a") | {"attemptId": "old", "status": "bad"}) == 200
    assert any("old" in s for s in env.logs)
    assert env.app.callback(body("a") | {"outputManifestKey": "b/result.json"}) == 400
    assert env.app.callback(body("missing")) == 404
    assert env.db.rows == before


def test_registration_recovery_ignores_out_of_order_failure(env):
    manifest = env.manifests["a/result.json"]
    manifest["objects"] = [{"key": "outside", "size": 3}]
    with pytest.raises(ValueError, match="manifest"):
        env.app.callback(body("a"))
    assert not env.db.rows["file"]
    assert env.app.callback(body("a") | {"status": "FAILED"}) == 200
    assert env.db.get("fcTask", "a")["status"] == "PROCESSING"
    del manifest["objects"]
    env.db.patch("fcTask", "a", {"deadline": NOW})
    assert env.app.recover(1) == 1
    assert env.db.get("fcTask", "a")["status"] == "SUCCEEDED"


def test_restarted_registration_ignores_stale_scan_after_lease_refresh(env, monkeypatch):
    service = env.app.callbacks
    saved = {"status": "PROCESSING", "resultManifestKey": "a/result.json"}
    env.db.patch("fcTask", "a", saved)
    observed = env.db.get("fcTask", "a")
    fresh_deadline = NOW + timedelta(minutes=5)
    env.db.patch("fcTask", "a", {"deadline": fresh_deadline})
    read_manifest = Mock(wraps=service.manifest)
    clock = Mock(return_value=NOW)
    restarted = replace(service, manifest=read_manifest, clock=clock)
    with monkeypatch.context() as scan:
        scan.setattr(env.db, "due", Mock(return_value=[observed]))
        restarted.recover()
    assert env.db.get("fcTask", "a") == observed | {"deadline": fresh_deadline}
    read_manifest.assert_not_called()

    clock.return_value = fresh_deadline
    restarted.recover()
    done = env.db.get("fcTask", "a")
    assert done["status"] == "SUCCEEDED" and done["finishTime"] == fresh_deadline
    assert restarted.handle(body("a") | {"status": "FAILED"}) == 200
    assert restarted.recover() == 0
    assert env.db.get("fcTask", "a") == done
    read_manifest.assert_called_once_with(saved["resultManifestKey"])


def test_retired_fallback_and_expired_task_are_terminal(env):
    env.db.patch("fcTask", "a", {"status": "FALLBACK_PENDING"})
    assert env.app.callback(body("a")) == 200
    assert env.app.recover() == 2
    assert env.app.recover() == 0
    assert env.db.get("transcode", "a")["status"] == "FAILED"
    assert env.db.get("fcTask", "a")["errorMessage"] == "Historical fallback has retired"
    assert env.db.get("fcTask", "b")["errorMessage"] == "Cloud task deadline expired"
    assert env.db.get("fcTask", "b")["status"] == "DEAD"
    assert env.db.get("transcode", "b")["status"] == "FAILED"


def test_ready_protected_and_future_job_untouched(env):
    env.db.update_status("v", "READY")
    env.db.patch("fcTask", "a", {"deadline": NOW + timedelta(seconds=1)})
    assert env.app.recover() == 1
    assert env.db.video("v")["status"] == "READY"
    assert env.ready == []


@pytest.mark.parametrize("failure", [None, "wrong-key", "missing-object", "missing-file", "bad-manifest"])
def test_cover_file_and_cover_record(env, failure):
    key = "a/i.jpg"
    env.db.patch("fcTask", "a", {"operation": "COVER", "payloadSnapshot": {"outputDir": "a", "imageKey": key}})
    env.db.rows["cover"]["a"] = {"fileId": "f", "videoId": "v", "status": "CREATED", "extension": "jpg",
                               "key": "original.jpg", "accessUrl": "https://objects.invalid/original.jpg"}
    env.db.rows["file"]["f"] = {}
    manifest = env.manifests["a/result.json"]
    manifest.update(operation="COVER", imageKey=key if failure != "wrong-key" else "other.jpg")
    if failure == "bad-manifest":
        manifest["schemaVersion"] = 2
    elif failure == "missing-file":
        del env.db.rows["file"]["f"]
    elif failure == "missing-object":
        env.app.callbacks.objects.cover_metadata = lambda key: None
    env.db.rows["video"]["v"].update(status="READY", title="new title")
    video = env.db.video("v")
    assert env.app.callback(body("a")) == env.app.callback(body("a")) == 200
    file, cover = env.db.get("file", "f"), env.db.get("cover", "a")
    if failure:
        assert env.db.get("fcTask", "a")["status"] == "FAILED"
        assert cover["status"] == "CREATED" and not file and not env.published
    else:
        assert env.db.get("fcTask", "a")["status"] == "SUCCEEDED"
        assert file == {"key": key, "fileStatus": "READY", "size": 3, "etag": "etag", "filename": "i.jpg",
                        "extension": "jpg", "storageClass": "Standard", "uploadTime": NOW, "acl": "public-read"}
        assert cover == {"fileId": "f", "videoId": "v", "status": "READY", "extension": "jpg", "key": key,
                         "finishTime": NOW, "result": manifest, "accessUrl": "https://objects.invalid/" + key}
        assert env.published == [key]
    assert env.db.video("v") == video and not env.ready


def test_oss_cover_metadata_and_acl():
    from unittest.mock import Mock

    from video_serverless.adapters.s3_storage import NoSuchKey

    bucket = Mock()
    objects = OssOutputObjects(bucket)
    key = "a/i.jpg"
    bucket.get_object.side_effect = NoSuchKey(404, "NoSuchKey")
    assert objects.cover_metadata(key) is None
    result = Mock(content_length=0, etag="etag", last_modified=int(NOW.timestamp()),
                  headers={"x-oss-storage-class": "IA"})
    bucket.get_object.side_effect = None
    bucket.get_object.return_value = result
    assert objects.cover_metadata(key) == StoredOutput(key, 0, "etag", "IA", NOW)
    result.close.assert_called_once()
    objects.publish_cover(key)
    bucket.put_object_acl.assert_called_once_with(key, "public-read")


def test_mongo_concurrent_completion_and_notification_recovery(env, tmp_path):
    import shutil
    import socket
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from threading import Barrier

    from pymongo import MongoClient

    from video_serverless.adapters.mongo_cloud_task_callback import MongoCloudTaskCallbacks

    binary = shutil.which("mongod")
    if not binary:
        pytest.skip("mongod unavailable")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen([binary, "--dbpath", str(tmp_path), "--bind_ip", "127.0.0.1", "--port", str(port),
                             "--replSet", "s13b", "--oplogSize", "32"], stdout=subprocess.DEVNULL)
    try:
        with MongoClient(addr, directConnection=True, serverSelectionTimeoutMS=10000) as admin:
            admin.admin.command("replSetInitiate", {"_id": "s13b", "members": [{"_id": 0, "host": addr}]})
        with MongoClient(addr, replicaSet="s13b", serverSelectionTimeoutMS=15000) as client:
            db = client.completion
            for name, rows in env.db.rows.items():
                db.create_collection(name)
                if rows:
                    db[name].insert_many(list(rows.values()))
            def unavailable(_):
                raise ConnectionError("notification unavailable")

            service = replace(env.app.callbacks, store=MongoCloudTaskCallbacks(db), on_ready=unavailable)
            barrier = Barrier(2)
            def complete(i):
                barrier.wait(timeout=10)
                try:
                    return service.handle(body(i))
                except ConnectionError:
                    return "pending"

            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(complete, ("a", "b")))
            assert set(results) == {200, "pending"}
            assert db.video.find_one()["status"] == "READY"
            assert db.tsFile.count_documents({}) == db.file.count_documents({}) == 2
            assert db.fcTask.count_documents({"readyPending": True}) == 1
            recovered = replace(service, clock=lambda: NOW + timedelta(minutes=5), on_ready=env.ready.append)
            assert recovered.recover() == 1
            assert recovered.recover() == 0
            assert env.ready == ["v"]
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def test_recovery_continues_after_bad_manifest(env):
    env.db.patch("fcTask", "a", {"status": "PROCESSING", "resultManifestKey": "a/result.json"})
    env.manifests["a/result.json"]["attemptId"] = "old"
    with pytest.raises(ExceptionGroup):
        env.app.recover()
    assert env.db.get("fcTask", "a")["status"] == "PROCESSING"
    assert env.db.get("fcTask", "a")["deadline"] > NOW
    assert env.db.get("fcTask", "b")["status"] == "DEAD"
