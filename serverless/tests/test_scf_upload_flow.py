"""Offline OpenAPI upload across requests to one Beijing SCF application."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from test_openapi_users import USER, VIDEOS, OpenAPIDatabase, VideoCollection, bearer
from test_openapi_webhooks import APP_A, APP_TOKEN, AUTH, NOW, SUCCESS, build
from test_scf_video_create import BASE, GOLDEN
from test_task_recovery import MemoryInbox

from video_serverless import backend_scf, upload_bootstrap
from video_serverless.business.task_recovery import RawTaskQueue


class UploadCollection(VideoCollection):
    def replace_one(self, query, document, *, upsert):
        guarded = "deletionStarted" in query
        expected = {"_id": document["_id"]}
        if guarded:
            assert not upsert
            expected["deletionStarted"] = {"$ne": True}
        assert query == expected
        for index, row in enumerate(self.docs):
            if row["_id"] == document["_id"] and not (guarded and row.get("deletionStarted")):
                self.docs[index] = deepcopy(document)
                return SimpleNamespace(matched_count=1)
        if upsert:
            self.docs.append(deepcopy(document))
        return SimpleNamespace(matched_count=0)

    def find_one(self, query, projection=None):
        query = query.copy()
        active = query.pop("deletionStarted", None)
        assert active in (None, {"$ne": True})
        row = super().find_one(query, projection)
        if active and row and row.get("deletionStarted"):
            return None
        return deepcopy(row)

    def find_one_and_update(self, query, update, *, return_document):
        assert return_document and set(query) == {"_id", "uploaderId"}
        row = super().find_one(query)
        if row is not None:
            row.update(deepcopy(update["$set"]))
        return deepcopy(row)


def upload_runtime(monkeypatch, **options):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = OpenAPIDatabase(video=UploadCollection(), file=UploadCollection())
    db.client = SimpleNamespace(topology_description=SimpleNamespace(
        has_known_servers=True, known_servers=[SimpleNamespace(server_type_name="Standalone")]))
    for user in (USER, "other"):
        db.user.docs.append({"_id": user, "token": "session-" + user, "createTime": NOW, "phone": "00000000000"})

    ids = Mock()
    ids.long_id.side_effect = ["flow-video", "flow-file"]
    ids.short_id.return_value = "flow-watch"
    monkeypatch.setattr(upload_bootstrap, "build_upload_identifiers", Mock(return_value=ids))
    payload = GOLDEN["success"]["request"]["json"]
    objects = Mock()
    objects.upload_credentials.side_effect = lambda key: SimpleNamespace(
        bucket="bucket", key=key, endpoint="endpoint", access_key_id="id",
        secret_key="secret", session_token="session", expiration="expiry")
    objects.metadata.return_value = SimpleNamespace(size=payload["size"], etag="etag", modified_at=NOW)
    queue = RawTaskQueue(MemoryInbox(), Mock(), lambda: NOW)
    app = build(db, creation_base_url=BASE, **options,
                upload_objects=objects, raw_completion_queue=queue)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)

    def snapshot():
        return (deepcopy(db.video.docs), deepcopy(db.file.docs), deepcopy(queue.inbox.rows),
                list(queue.delivery.mock_calls), list(objects.mock_calls), list(ids.mock_calls))

    return db, objects, queue, runtime, payload, snapshot


def test_upload_flow(monkeypatch):
    db, objects, queue, runtime, payload, snapshot = upload_runtime(monkeypatch, openapi_video_create=True)

    db.oAuthApp.docs.append({"_id": APP_A, "status": "active"})
    other = "2" * 32
    for user, token in ((USER, APP_TOKEN), ("other", other)):
        db.oAuthToken.docs.append(dict(accessToken=token, appId=str(APP_A), userId=user, expiresAt=NOW))

    def post(path, auth=AUTH, status=200):
        response = backend_scf.main_handler({
            "httpMethod": "POST", "path": path,
            "headers": {"Host": "serverless.oneclick.video", "Content-Type": "application/json",
                        "X-User-Id": USER, **auth},
            "queryString": {"userId": USER, "fileId": "ignored"},
            "body": json.dumps(payload) if path == VIDEOS else "",
        }, None)
        assert response["statusCode"] == status
        if status == 200:
            return json.loads(response["body"])

    created = post(VIDEOS)
    assert created["code"] == 0
    video_id, file_id = created["data"]["videoId"], created["data"]["fileId"]
    video, = db.video.docs
    raw, = db.file.docs
    assert video["_id"] == raw["videoId"] == video_id
    assert raw["_id"] == video["rawFileId"] == file_id
    assert video["ownerId"] == video["uploaderId"] == raw["uploaderId"] == USER
    assert raw["fileStatus"] == "CREATED" and raw["key"]
    credentials = f"{VIDEOS}/{video_id}/upload-credentials"
    complete = f"{VIDEOS}/{video_id}/upload-complete"

    before = snapshot()
    assert post(credentials, bearer(other))["code"] == 23
    assert post(complete)["code"] == 32
    assert snapshot() == before
    signed = post(credentials)
    assert signed["code"] == 0 and signed["data"]["key"] == raw["key"]
    assert signed["data"]["provider"] == raw["provider"]
    objects.upload_credentials.assert_called_once_with(raw["key"])

    def finish(auth, status=200):
        response = backend_scf.main_handler({
            "httpMethod": "GET", "path": "/file/uploadFinish",
            "headers": {"Host": "serverless.oneclick.video", **auth},
            "queryString": {"fileId": file_id},
        }, None)
        assert response["statusCode"] == status
        if status == 200:
            return json.loads(response["body"])

    owner = {"token": "session-" + USER}
    before = snapshot()
    finish({}, 401)
    finish(AUTH, 401)
    assert finish({"token": "session-other"})["code"] == 33
    assert snapshot() == before
    runtime.reset_mock()
    with monkeypatch.context() as preview:
        preview.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
        for path in (VIDEOS, credentials, complete):
            post(path, status=403)
        finish(owner, 403)
    runtime.assert_not_called()
    assert snapshot() == before
    assert finish(owner) == SUCCESS
    objects.metadata.assert_called_once_with(raw["key"])
    assert db.file.docs[0]["fileStatus"] == "READY"
    assert not queue.inbox.rows and not queue.delivery.mock_calls
    before = snapshot()
    assert post(complete, bearer(other))["code"] == 23
    assert snapshot() == before
    assert post(complete) == SUCCESS
    task = f"raw-completion-{video_id}"
    assert list(queue.inbox.rows) == [task]
    assert queue.inbox.rows[task]["status"] == "SUBMITTED"
    assert queue.inbox.rows[task]["deliveryConfirmed"] is True
    submitted = snapshot()
    assert post(complete) == SUCCESS
    assert snapshot() == submitted
    queue.delivery.send.assert_called_once_with(task, task, 1)
    assert (db.video.docs, db.file.docs) == before[:2]
