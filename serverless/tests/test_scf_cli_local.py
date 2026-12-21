"""Offline CLI upload-local registration and unsupported single-rendition finish."""

from copy import deepcopy

from test_openapi_users import USER
from test_openapi_webhooks import SUCCESS
from test_scf_cli_upload import cli_request
from test_scf_upload_flow import UploadCollection, upload_runtime

from video_serverless import backend_scf


def test_cli_local_registration(monkeypatch):
    db, objects, queue, runtime, payload, snapshot = upload_runtime(
        monkeypatch, video_admin=True, local_transcode_registration=True)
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
    for token in ("session-" + USER, None, "session-other"):
        headers = {"Host": "serverless.oneclick.video"}
        if token:
            headers["token"] = token
        response = backend_scf.main_handler({**finish, "headers": headers}, None)
        assert response["statusCode"] == 404
        assert state() == registered

    runtime.reset_mock()
    with monkeypatch.context() as preview:
        preview.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
        assert backend_scf.main_handler(finish, None)["statusCode"] == 403
    runtime.assert_not_called()
    assert state() == registered
