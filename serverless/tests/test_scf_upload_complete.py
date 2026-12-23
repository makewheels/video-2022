"""OpenAPI upload completion through video-2022-backend in ap-beijing."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_openapi_webhooks import AUTH, NOW, SUCCESS, build
from test_scf_upload_credentials import db as db
from test_task_recovery import MemoryInbox

from video_serverless import backend_scf
from video_serverless.business.task_recovery import RawTaskQueue


@pytest.mark.parametrize("case,status,code", [
    ("success", 200, 0), ("other", 200, 23), ("missing", 200, 22),
    ("anonymous", 401, 401), ("invalid", 401, 401), ("unbound", 200, 15), ("unknown", 200, 14),
    ("ready", 200, 25), ("missing_file", 200, 31), ("pending", 200, 32),
    ("default", 404, None), ("disabled", 404, None), ("preview", 403, None),
])
def test_complete(monkeypatch, db, case, status, code):
    queue = RawTaskQueue(MemoryInbox(), Mock(), lambda: NOW)
    find_video = db.video.find_one

    def read_video(query, projection=None):
        # Support the raw store's active-video filter and return detached Mongo documents.
        query = query.copy()
        active_only = query.pop("deletionStarted", None) == {"$ne": True}
        row = find_video(query, projection)
        if active_only and row and row.get("deletionStarted"):
            return None
        return deepcopy(row)

    db.video.find_one = read_video
    db.file.docs[0]["fileStatus"] = "READY"
    headers = AUTH
    if case == "other":
        db.video.docs[0]["uploaderId"] = "other"
    elif case == "missing":
        db.video.docs.clear()
    elif case == "anonymous":
        headers = {}
    elif case == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    elif case in ("unbound", "unknown"):
        db.oAuthToken.docs[0]["userId"] = None if case == "unbound" else "unknown"
    elif case == "ready":
        db.video.docs[0]["status"] = "READY"
    elif case == "missing_file":
        db.file.docs.clear()
    elif case == "pending":
        db.file.docs[0]["fileStatus"] = "CREATED"
    elif case == "preview":
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    before = deepcopy((db.video.docs, db.file.docs))
    options = {} if case == "default" else {"raw_completion_queue": None if case == "disabled" else queue}
    app = build(db, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    event = {
        "httpMethod": "POST", "path": "/api/v1/videos/video/upload-complete",
        "headers": {"Host": "serverless.oneclick.video", **headers},
        "queryStringParameters": {"videoId": "ignored"},
    }
    response = backend_scf.main_handler(event, None)
    assert response["statusCode"] == status
    if code is not None:
        assert json.loads(response["body"])["code"] == code
    if case == "success":
        assert json.loads(response["body"]) == SUCCESS
        replay = backend_scf.main_handler(event, None)
        assert replay["statusCode"] == 200 and json.loads(replay["body"]) == SUCCESS
        task = "raw-completion-video"
        assert list(queue.inbox.rows) == [task]
        assert queue.inbox.rows[task]["status"] == "SUBMITTED"
        assert queue.inbox.rows[task]["deliveryConfirmed"] is True
        queue.delivery.send.assert_called_once_with(task, task, 1)
    else:
        assert not queue.inbox.rows
        queue.delivery.send.assert_not_called()
    assert (db.video.docs, db.file.docs) == before
    if case == "preview":
        runtime.assert_not_called()
