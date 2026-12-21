"""Offline CLI upload-local registration and optional single-rendition finish."""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest
from test_local_scan_application import scan as scan
from test_openapi_users import USER
from test_openapi_webhooks import SUCCESS
from test_scf_cli_upload import cli_request
from test_scf_upload_flow import UploadCollection, upload_runtime

from video_serverless import backend_scf
from video_serverless.business.local_transcode_finish import LocalTranscodeFinish


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_local_registration(monkeypatch, scan, enabled):
    events = Mock()
    completion = LocalTranscodeFinish(scan.store, scan.app.registration, scan.app.readiness, events, scan.ready)
    db, objects, queue, runtime, payload, snapshot = upload_runtime(
        monkeypatch, video_admin=True, local_transcode_registration=True,
        local_transcode_finish=completion if enabled else None)
    lookup = db.user.find_one
    db.user.find_one = lambda query, projection=None, **kwargs: lookup(query, **kwargs)
    db["transcode"] = UploadCollection()
    created = cli_request(("POST", "/video/create", {
        "videoType": "USER_UPLOAD", "rawFilename": "clip.mp4", "size": payload["size"],
        "ttl": "PERMANENT", "transcodeMode": "LOCAL",
    }))
    assert created["code"] == 0
    video_id = created["data"]["videoId"]
    file_query = {"fileId": created["data"]["fileId"]}
    assert cli_request(("GET", "/file/getUploadCredentials", file_query))["code"] == 0
    assert cli_request(("GET", "/file/uploadFinish", file_query)) == SUCCESS
    assert cli_request(("GET", "/video/rawFileUploadFinish", {"videoId": video_id})) == SUCCESS
    task = f"raw-completion-{video_id}"
    assert list(queue.inbox.rows) == [task]
    queue.delivery.send.assert_called_once_with(task, task, 1)
    submitted = snapshot()[2:4]
    source, = db.file.docs
    assert source["fileStatus"] == "READY"
    objects.metadata.assert_called_once_with(source["key"])

    media = {
        "width": 1280, "height": 720, "displayWidth": 1280, "displayHeight": 720,
        "videoCodec": "h264", "audioCodec": "aac", "bitrate": 2400, "frameRateMode": "CFR",
        "sar": "1:1", "rotation": 0, "pixFmt": "yuv420p", "bitDepth": 8,
        "colorPrimaries": "bt709", "colorTransfer": "bt709", "colorSpace": "bt709",
        "colorRange": "tv", "dynamicRange": "SDR", "audioTrackCount": 1,
    }
    register = ("POST", "/transcode/local/createTranscode", {
        "videoId": video_id, "resolution": "720p", **media, "durationMs": 12345,
        "frameRate": 30000 / 1001, "frameRateFraction": "30000/1001",
    })

    def state():
        return snapshot(), deepcopy(db.transcode.docs)

    before = state()
    cli_request(register, None, 401)
    assert state() == before
    assert cli_request(register, "other")["code"] == 23
    assert state() == before
    runtime.reset_mock()
    with monkeypatch.context() as preview:
        preview.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
        cli_request(register, status=403)
    runtime.assert_not_called()
    assert state() == before

    response = cli_request(register)
    assert response["code"] == 0, response
    data = response["data"]
    video, = db.video.docs
    lane, = db.transcode.docs
    assert video["_id"] == lane["videoId"] == video_id
    assert video["rawFileId"] == source["_id"] == file_query["fileId"]
    assert video["uploaderId"] == lane["userId"] == USER
    assert video["transcodeMode"] == "LOCAL"
    assert video["status"] == lane["status"] == "TRANSCODING"
    assert video["mediaInfo"].items() >= dict(media, duration=12345, frameRate="30000/1001").items()
    lane_id = f"tr_local_{video_id}_720p"
    assert video["transcodeIds"] == [lane_id]
    assert lane["_id"] == data["transcodeId"] == lane_id
    assert lane["provider"] == "LOCAL_TRANSCODE" and lane["sourceKey"] == source["key"]
    assert lane["resolution"] == data["resolution"] == "720p"
    assert (lane["actualWidth"], lane["actualHeight"]) == (1280, 720)
    assert data["outputDir"].endswith(f"/{video_id}/transcode/{lane_id}")
    key = f"{data['outputDir']}/{lane_id}.m3u8"
    assert lane["m3u8Key"] == data["m3u8Key"] == key
    objects.upload_credentials.assert_called_with(key)
    expected = {"endpoint": "endpoint", "bucket": "bucket", "accessKeyId": "id",
                "secretKey": "secret", "sessionToken": "session"}
    assert data["uploadCredentials"].items() >= expected.items()
    assert snapshot()[2:4] == submitted

    # CLI sends the returned ID in the POST query, without a JSON body.
    finish = {
        "httpMethod": "POST", "path": "/transcode/local/finishTranscode",
        "headers": {"Host": "serverless.oneclick.video", "token": "session-" + USER},
        "queryString": {"transcodeId": data["transcodeId"]},
    }
    registered = state()
    runtime.reset_mock()
    with monkeypatch.context() as preview:
        preview.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
        assert backend_scf.main_handler(finish, None)["statusCode"] == 403
    runtime.assert_not_called()
    assert state() == registered

    def request(token):
        headers = {"Host": "serverless.oneclick.video"}
        if token:
            headers["token"] = token
        return backend_scf.main_handler({**finish, "headers": headers}, None)

    owner = finish["headers"]["token"]
    if not enabled:
        for token in (owner, None, "session-other"):
            assert request(token)["statusCode"] == 404
            assert state() == registered
        return

    def result(token=owner):
        response = request(token)
        assert response["statusCode"] == 200
        return json.loads(response["body"])

    store = scan.store
    store.video_exists.side_effect = lambda i: i == video_id
    store.user_exists.side_effect = lambda i: i in (USER, "other")
    store.video.side_effect = lambda i: video.copy() if i == video_id else None
    scan.lanes.clear()
    scan.lanes[lane_id] = lane
    store.save_transcode.side_effect = lambda row: lane.update(row)
    store.update_status.side_effect = lambda i, status: video.update(status=status)
    outputs = scan.app.registration.objects
    playlist = "#EXTM3U\n#EXTINF:1,\nclip.ts\n#EXT-X-ENDLIST"
    outputs.read_text.side_effect = outputs.signed_playlist.side_effect = {key: playlist}.get
    assert request(None)["statusCode"] == 401
    assert result("session-other")["code"] == 23
    assert not outputs.mock_calls
    assert state() == registered

    assert result()["code"] == 1
    outputs.read_text.assert_called_once_with(key)
    store.save_file.assert_not_called()
    assert state() == registered
    store.save_transcode.assert_not_called()
    events.publish_transcode_completed.assert_not_called()
    scan.ready.assert_not_called()

    prefix = data["outputDir"] + "/"
    scan.sizes[prefix + "clip.ts"] = 2
    assert result() == SUCCESS
    assert lane["status"] == "FINISHED" and video["status"] == "READY"
    assert lane["m3u8Content"] == playlist
    outputs.list_outputs.assert_called_with(prefix)
    calls = outputs.mock_calls.copy()
    assert result() == SUCCESS
    assert result("session-other")["code"] == 23
    assert outputs.mock_calls == calls
    store.scan_covers.assert_not_called()
    assert [call.args[0]["status"] for call in store.save_transcode.call_args_list] == [
        "TRANSCODING", "FINISHED"]
    store.save_file.assert_called_once()
    store.insert_segments.assert_called_once()
    events.publish_transcode_completed.assert_called_once_with(video_id, lane_id, "")
    scan.ready.assert_called_once_with(video_id)
