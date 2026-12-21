"""Ordinary CLI upload against one offline Beijing video-2022-backend SCF."""

import json

from test_openapi_users import USER
from test_openapi_webhooks import SUCCESS
from test_scf_upload_flow import upload_runtime

from video_serverless import backend_scf


def test_cli_upload_with_metadata(monkeypatch):
    db, objects, queue, runtime, _, snapshot = upload_runtime(monkeypatch, video_admin=True)

    def request(step, user=USER, status=200):
        method, path, params = step
        headers = {"Host": "serverless.oneclick.video"}
        if user:
            headers["token"] = "session-" + user
        event = {"httpMethod": method, "path": path, "headers": headers}
        if method == "POST":
            headers["Content-Type"] = "application/json"
            event["body"] = json.dumps(params)
        else:
            event["queryString"] = params
        response = backend_scf.main_handler(event, None)
        assert response["statusCode"] == status
        if status == 200:
            return json.loads(response["body"])

    create = ("POST", "/video/create", {
        "videoType": "USER_UPLOAD", "rawFilename": "clip.mp4", "size": 1024, "ttl": "PERMANENT",
    })
    created = request(create)
    assert created["code"] == 0
    video_id = created["data"]["videoId"]
    file_query = {"fileId": created["data"]["fileId"]}
    credentials = ("GET", "/file/getUploadCredentials", file_query)
    finish = ("GET", "/file/uploadFinish", file_query)
    metadata = {"title": "CLI 标题", "description": "上传说明", "visibility": "PRIVATE"}
    update = ("POST", "/video/updateInfo", {"id": video_id, **metadata})
    complete = ("GET", "/video/rawFileUploadFinish", {"videoId": video_id})

    before = snapshot()
    assert request(credentials, "other")["code"] == 33
    assert snapshot() == before
    signed = request(credentials)
    assert signed["code"] == 0
    key = db.file.docs[0]["key"]
    expected = {"endpoint": "endpoint", "bucket": "bucket", "key": key,
                "accessKeyId": "id", "secretKey": "secret", "sessionToken": "session"}
    assert {field: signed["data"][field] for field in expected} == expected
    objects.upload_credentials.assert_called_once_with(key)
    assert request(finish) == SUCCESS
    objects.metadata.assert_called_once_with(key)
    assert db.file.docs[0]["fileStatus"] == "READY"

    before = snapshot()
    assert request(update, "other")["code"] == 23
    request(complete, None, 401)
    runtime.reset_mock()
    with monkeypatch.context() as preview:
        preview.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
        for step in (create, credentials, finish, update, complete):
            request(step, status=403)
    runtime.assert_not_called()
    assert snapshot() == before

    assert request(update)["code"] == 0
    video, = db.video.docs
    assert video["_id"] == video_id and video.get("transcodeMode") != "LOCAL"
    assert {field: video[field] for field in metadata} == metadata
    assert not queue.inbox.rows and not queue.delivery.mock_calls
    saved = snapshot()[:2]
    assert request(complete) == SUCCESS
    task = f"raw-completion-{video_id}"
    assert list(queue.inbox.rows) == [task]
    assert queue.inbox.rows[task]["deliveryConfirmed"] is True
    submitted = snapshot()
    assert submitted[:2] == saved
    assert request(complete) == SUCCESS
    assert snapshot() == submitted
    queue.delivery.send.assert_called_once_with(task, task, 1)
