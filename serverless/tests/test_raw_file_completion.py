"""Raw-upload HTTP contract, worker side effects and bounded OSS reads."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient
from test_file_uploads import NOW, backend
from test_file_uploads import database as database
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_raw_file_completion import MongoRawFileCompletion
from video_serverless.adapters.oss_raw_objects import OssRawObjects
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.business.file_uploads import UploadFileError
from video_serverless.business.raw_file_completion import RawFileCompletion
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH

CASES = json.loads((Path(__file__).parents[1] / "contracts/raw-file-completion/cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["scenario"])
def test_acceptance_contract(database, case):
    scenario = case["scenario"]
    if scenario != "missing-video":
        database.video.insert_one({"_id": "v", "rawFileId": "f", "uploaderId": "another-user",
                                   "status": "READY" if scenario == "ready-video" else "CREATED"})
    if scenario in {"pending-file", "accepted"}:
        database.file.insert_one({"_id": "f", "fileStatus": "READY" if scenario == "accepted" else "CREATED"})
    queue = Mock()
    with TestClient(create_user_asgi(backend(database, raw_completion_queue=queue))) as client:
        assert client.get(RAW_COMPLETION_PATH).status_code == 401
        response = client.get(RAW_COMPLETION_PATH, params={"videoId": "v"}, headers={"token": "fixture-upload-token"})
        assert response.status_code == 200 and response.json() == case["response"]
    assert queue.method_calls == ([call.submit("v")] if scenario == "accepted" else [])


@pytest.fixture
def worker(database):
    database.transcode.delete_many({})
    database.video.insert_one({"_id": "v", "rawFileId": "f", "status": "CREATED"})
    database.file.insert_one({"_id": "f", "key": "new", "deleted": False})
    effects = Mock()
    effects.objects.md5.return_value = "digest"
    return RawFileCompletion(MongoRawFileCompletion(lambda: database), effects.objects, effects.tasks, lambda: NOW)


@pytest.mark.parametrize("status", ["READY", "TRANSCODING", "TRANSCODING_PARTLY_COMPLETE"])
def test_guard_precedes_file_read(database, worker, status):
    database.file.delete_many({})
    database.video.update_one({}, {"$set": {"status": status}})
    worker.process("v")
    assert database.video.find_one()["status"] == status
    assert not worker.objects.method_calls and not worker.tasks.method_calls


def test_local_stops_after_prepare(database, worker):
    database.video.update_one({}, {"$set": {"transcodeMode": "LOCAL"}})
    worker.process("v")
    assert database.video.find_one()["status"] == "PREPARE_TRANSCODING"
    assert "md5" not in database.file.find_one()
    assert not worker.objects.method_calls and not worker.tasks.method_calls


def test_accepted_upload_does_not_dispatch_after_video_deleted_during_md5(database, worker):
    def remove_video(_):
        database.video.delete_one({"_id": "v"})
        database.file.delete_one({"_id": "f"})
        return "digest"

    worker.objects.md5.side_effect = remove_video
    worker.process("v")
    worker.process("v")
    worker.objects.md5.assert_called_once_with("new")
    assert not worker.tasks.method_calls
    assert database.video.find_one() is None and database.file.find_one() is None


@pytest.mark.parametrize("kind", ["USER_UPLOAD", "YOUTUBE"])
def test_new_source_launches_tasks(database, worker, kind):
    database.video.update_one({}, {"$set": {"videoType": kind}})
    worker.process("v")
    worker.process("v")
    assert database.file.find_one()["md5"] == "digest"
    assert database.video.find_one()["status"] == "TRANSCODING"
    assert worker.tasks.method_calls == [call.transcode("v")] + ([call.cover("v")] if kind == "USER_UPLOAD" else [])


@pytest.mark.parametrize("invalid",
                         [None, "deleted", "missing-object", "pending-video", "pending-lane", "missing-m3u8"])
def test_origin_eligibility_and_link_order(database, worker, invalid):
    database.file.insert_one({"_id": "old-f", "key": "old", "videoId": "old-v",
                              "md5": "digest", "deleted": invalid == "deleted"})
    database.video.insert_one({"_id": "old-v", "status": "CREATED" if invalid == "pending-video" else "READY",
                               "transcodeIds": ["t"], "coverId": "cover", "ownerId": "owner"})
    database.transcode.insert_one({"_id": "t", "status": "TRANSCODING" if invalid == "pending-lane" else "FAILED",
                                   "m3u8Key": "playlist"})
    worker.objects.exists.side_effect = lambda key: (invalid, key) not in {
        ("missing-object", "old"), ("missing-m3u8", "playlist")}

    def delete(key):
        assert key == "new"
        file = database.file.find_one({"_id": "f"})
        video = database.video.find_one({"_id": "v"})
        assert file["hasLink"] and file["linkFileId"] == "old-f" and file["linkFileKey"] == "old"
        assert not file["deleted"] and file["md5"] == "digest"
        assert video["link"] == {"hasLink": True, "linkVideoId": "old-v"}
        assert video["transcodeIds"] == ["t"] and video["coverId"] == "cover" and video["ownerId"] == "owner"
        assert video["status"] == "PREPARE_TRANSCODING"

    worker.objects.delete.side_effect = delete
    worker.process("v")
    if invalid:
        worker.objects.delete.assert_not_called()
        assert worker.tasks.method_calls == [call.transcode("v"), call.cover("v")]
    else:
        worker.objects.delete.assert_called_once_with("new")
        file = database.file.find_one({"_id": "f"})
        assert file["deleted"] and file["deleteTime"] == file["updateTime"]
        assert database.video.find_one({"_id": "v"})["status"] == "READY"
        assert worker.tasks.method_calls == [call.video_ready("v")]


@pytest.mark.parametrize("broken", [False, True])
def test_large_object_md5_and_stream_cleanup(broken):
    bucket = Mock()
    remaining = 17 * 1024 * 1024 + 7
    expected = hashlib.md5(usedforsecurity=False)
    calls = []

    def read(size):
        nonlocal remaining
        assert 0 < size <= 1024 * 1024
        if broken and calls:
            raise OSError("read interrupted")
        block = bytes([len(calls)]) * min(size, remaining)
        remaining -= len(block)
        calls.append(len(block))
        expected.update(block)
        return block

    stream = SimpleNamespace(read=read, resp=SimpleNamespace(response=Mock()))
    bucket.get_object.return_value = stream
    store = Mock()
    store.video.return_value = {"rawFileId": "f"}
    store.file.return_value = {"_id": "f", "key": "new"}
    store.by_md5.return_value = None
    processor = RawFileCompletion(store, OssRawObjects(bucket), Mock(), lambda: NOW)
    if broken:
        with pytest.raises(UploadFileError, match="计算文件MD5失败") as error:
            processor.process("v")
        assert error.value.code == 1
        store.update_status.assert_called_once_with("v", "PREPARE_TRANSCODING")
        store.update_md5.assert_not_called()
        assert not processor.tasks.method_calls
    else:
        processor.process("v")
        assert calls[-2:] == [7, 0] and len(calls) == 19
        store.update_md5.assert_called_once_with("f", expected.hexdigest())
    bucket.get_object.assert_called_once_with("new")
    stream.resp.response.close.assert_called_once_with()


@pytest.mark.parametrize("path", ["guard", "local", "duplicate", "new"])
def test_worker_calls_in_java_order(path):
    effects = Mock()
    video = {"_id": "v", "rawFileId": "f", "link": {}, "status": "READY" if path == "guard" else "CREATED",
             "transcodeMode": "LOCAL" if path == "local" else "AUTO"}
    effects.store.video.side_effect = [video, {"status": "READY", "transcodeIds": []}]
    effects.store.file.return_value = {"_id": "f", "key": "new"}
    effects.objects.md5.return_value = "digest"
    old_file = {"_id": "old-f", "key": "old", "videoId": "old-v"}
    effects.store.by_md5.return_value = old_file if path == "duplicate" else None
    effects.store.lanes.return_value = []
    RawFileCompletion(effects.store, effects.objects, effects.tasks, lambda: NOW).process("v")
    expected = [call.store.video("v")]
    if path != "guard":
        expected += [call.store.file("f"), call.store.update_status("v", "PREPARE_TRANSCODING")]
    if path in {"new", "duplicate"}:
        expected += [call.objects.md5("new"), call.store.by_md5("digest")]
        if path == "duplicate":
            expected += [call.objects.exists("old"), call.store.video("old-v"), call.store.lanes([])]
        expected += [call.store.update_md5("f", "digest")]
    if path == "new":
        expected += [call.store.update_status("v", "TRANSCODING"), call.tasks.transcode("v"), call.tasks.cover("v")]
    if path == "duplicate":
        file = effects.store.file.return_value
        expected += [call.store.save_file(file), call.store.save_video(video), call.objects.delete("new"),
                     call.store.save_file(file), call.store.update_status("v", "READY"), call.tasks.video_ready("v")]
    assert effects.mock_calls == expected
