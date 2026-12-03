import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from video_serverless.adapters.mongo_local_covers import MongoLocalCovers
from video_serverless.business.youtube_covers import YoutubeCoverCompletion, YoutubeCoverTransferError
from video_serverless.cloud_task_callback_application import YOUTUBE_COVER_CALLBACK_PATH, CloudTaskCallbackApplication
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.ports.youtube import YoutubeResponse
from video_serverless.upload_bootstrap import build_youtube_cover_transfer

NOW = datetime(2026, 11, 30, 20, tzinfo=UTC)
BASE = "https://backend.invalid"
KEY = "videos/u/202612/v/cover/c_cover/f_file.jpg"
THUMBNAIL = "https://i.ytimg.com/vi/id/sddefault.jpg"


@pytest.fixture
def history():
    video = {"_id": "v", "uploaderId": "u", "provider": "ALIYUN_OSS", "videoType": "YOUTUBE",
             "status": "TRANSCODING", "createTime": NOW,
             "youTube": {"videoInfo": {"snippet": {"thumbnails": {"standard": {"url": THUMBNAIL}}}}}}
    store = Mock(video=Mock(side_effect=lambda video_id: deepcopy(video)))
    objects = Mock()
    youtube = Mock(transfer_file=Mock(return_value=YoutubeResponse(202, b"")))
    transfer = build_youtube_cover_transfer(
        Mock(), youtube, SimpleNamespace(long_id=lambda prefix: {"c_": "c_cover", "f_": "f_file"}[prefix]),
        local_timezone=timezone(timedelta(hours=8)), access_base_url="https://objects.invalid/",
        callback_base_url=BASE + "/",
    )
    clocks = iter((NOW, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)))

    def clock():
        return next(clocks)

    transfer = replace(transfer, store=store, clock=clock, mission_id=lambda: "mission")
    completion = YoutubeCoverCompletion(store, objects, clock)
    return SimpleNamespace(video=video, store=store, transfer=transfer, youtube=youtube, objects=objects,
                           application=CloudTaskCallbackApplication(Mock(), secret="fixture",
                                                                    youtube_covers=completion))


def request(history, *, header="fixture", cover_id="c_cover", method="GET"):
    path = YOUTUBE_COVER_CALLBACK_PATH
    metadata = RequestMetadata(method, path, BASE + path, "127.0.0.1",
                               headers=() if header is None else (("X-Callback-Secret", header),),
                               parameters=() if cover_id is None else (("coverId", cover_id),))
    return history.application.dispatch(metadata, b"").response


def test_youtube_transfer_fields_and_callback_order(history):
    cover = {}
    history.store.save_cover.side_effect = cover.update
    history.store.cover.side_effect = lambda ident: dict(cover)

    def fast_callback(body):
        assert body == {
            "missionId": "mission", "fileId": "f_file", "provider": "ALIYUN_OSS",
            "key": KEY, "downloadUrl": THUMBNAIL,
            "getUploadCredentialsUrl": BASE + "/file/getUploadCredentials?fileId=f_file&token=test%2Btoken",
            "fileUploadFinishCallbackUrl": BASE + "/file/uploadFinish?fileId=f_file&token=test%2Btoken",
            "businessUploadFinishCallbackUrl": (
                BASE + YOUTUBE_COVER_CALLBACK_PATH + "?coverId=c_cover&token=test%2Btoken"
            ),
        }
        assert cover == {
            "_id": "c_cover", "userId": "u", "videoId": "v", "fileId": "f_file", "provider": "YOUTUBE_COVER",
            "status": "CREATED", "extension": "jpg", "key": KEY, "accessUrl": "https://objects.invalid/" + KEY,
            "createTime": NOW,
        }
        assert history.store.save_file.call_args.args[0] == {
            "_id": "f_file", "uploaderId": "u", "videoId": "v", "fileType": "COVER", "videoType": "YOUTUBE",
            "fileStatus": "CREATED", "provider": "ALIYUN_OSS", "key": KEY, "extension": "jpg",
            "rawFilename": "sddefault.jpg", "createTime": NOW, "updateTime": NOW, "deleted": False, "hasLink": False,
        }
        history.store.attach_cover.assert_not_called()
        history.video["status"] = "READY"
        assert json.loads(request(history).body) == {"code": 0, "message": "success", "data": None}
        cover.update(status="READY", finishTime=NOW + timedelta(seconds=1))
        return YoutubeResponse(202, b"")

    history.youtube.transfer_file.side_effect = fast_callback
    assert history.transfer.submit("v", "test+token") == "c_cover"
    history.store.attach_cover.assert_called_once_with("v", "c_cover")
    assert json.loads(request(history).body)["code"] == 0
    assert [call.args for call in history.store.mark_youtube_cover_ready.call_args_list] == [
        ("c_cover", NOW + timedelta(seconds=1)), ("c_cover", NOW + timedelta(seconds=2)),
    ]
    assert history.store.save_file.call_count == history.store.save_cover.call_count == 1
    history.objects.cover_metadata.assert_not_called()
    history.objects.publish_cover.assert_not_called()


@pytest.mark.parametrize(("provider", "code"), [
    ("ALIYUN_CLOUD_FUNCTION_COVER", 31), ("ALIYUN_MPS_SNAPSHOT", 31), ("YOUTUBE_COVER", 0), (None, 0),
])
def test_youtube_callback_only_checks_legacy_fc_and_mps_objects_even_on_duplicate(history, provider, code):
    history.store.cover.return_value = {"provider": provider, "key": KEY, "status": "READY"}
    history.objects.cover_metadata.return_value = None
    response = request(history)
    assert response.status == 200 and json.loads(response.body)["code"] == code
    if code == 31:
        history.objects.cover_metadata.assert_called_once_with(KEY)
        history.store.mark_youtube_cover_ready.assert_not_called()
    else:
        history.objects.cover_metadata.assert_not_called()
        history.store.mark_youtube_cover_ready.assert_called_once_with("c_cover", NOW)


def test_youtube_callback_errors_do_not_write(history):
    history.store.cover.return_value = None
    assert request(history, header=None).status == 403
    assert request(history, header="wrong").status == 403
    assert request(history, cover_id=None).status == 400
    assert request(history, method="POST").status == 405
    history.store.cover.assert_not_called()
    assert json.loads(request(history).body) == {"code": 41, "message": "封面不存在", "data": None}
    history.store.cover.return_value = {"provider": "ALIYUN_MPS_SNAPSHOT", "key": KEY}
    history.objects.cover_metadata.side_effect = OSError()
    assert request(history).status == 500
    history.store.mark_youtube_cover_ready.assert_not_called()


@pytest.mark.parametrize("failure", [YoutubeResponse(503, b""), TimeoutError()])
def test_transfer_failure_keeps_created_records_and_existing_cover_link(history, failure):
    if isinstance(failure, Exception):
        history.youtube.transfer_file.side_effect = failure
    else:
        history.youtube.transfer_file.return_value = failure
    with pytest.raises(YoutubeCoverTransferError):
        history.transfer.submit("v", "fixture")
    assert history.store.save_cover.call_args.args[0]["status"] == "CREATED"
    assert history.store.save_file.call_args.args[0]["fileStatus"] == "CREATED"
    history.store.attach_cover.assert_not_called()


def test_missing_standard_thumbnail_does_not_fall_back_to_high(history):
    history.video["youTube"]["videoInfo"]["snippet"]["thumbnails"] = {"high": {"url": THUMBNAIL}}
    with pytest.raises(YoutubeCoverTransferError, match="Missing standard"):
        history.transfer.submit("v", "fixture")
    history.youtube.transfer_file.assert_not_called()
    history.store.attach_cover.assert_not_called()


def test_youtube_mongo_writes_are_field_updates_without_upsert():
    database = Mock()
    collection = database.get_collection.return_value
    collection.update_one.return_value.matched_count = 1
    covers = MongoLocalCovers(lambda: database)
    covers.attach_cover("v", "c_cover")
    collection.update_one.assert_called_once_with({"_id": "v"}, {"$set": {"coverId": "c_cover"}})
    collection.update_one.reset_mock()
    assert covers.mark_youtube_cover_ready("c_cover", NOW)
    collection.update_one.assert_called_once_with({"_id": "c_cover"}, {"$set": {"status": "READY", "finishTime": NOW}})
