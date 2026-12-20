"""OpenAPI comment deletion through the Beijing SCF event entry point."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_openapi_users import USER, OpenAPIDatabase, VideoCollection
from test_openapi_webhooks import APP_A, APP_TOKEN, AUTH, NOW, SUCCESS, build

from video_serverless import backend_scf


class Collection(VideoCollection):
    def delete_many(self, query):
        for row in list(self.find(query)):
            self.docs.remove(row)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = OpenAPIDatabase()
    db.client = SimpleNamespace(topology_description=SimpleNamespace(
        has_known_servers=True, known_servers=[SimpleNamespace(server_type_name="Standalone")]))
    db.oAuthApp.docs.append({"_id": APP_A, "status": "active"})
    db.oAuthToken.docs.append(dict(accessToken=APP_TOKEN, appId=str(APP_A), userId=USER, expiresAt=NOW))
    db.user.docs.append({"_id": USER, "createTime": NOW, "phone": "00000000000"})
    db.video.docs.append({"_id": "video", "uploaderId": "owner", "commentCount": 3})
    db["comment"] = Collection()
    db["comment_like"] = Collection()
    for key, parent in [("root", None), ("reply", "root"), ("other", None)]:
        db.comment.docs.append(dict(_id=key, videoId="video", userId=USER if key == "root" else "other",
                                    parentId=parent))
        db.comment_like.docs.append({"commentId": key})
    return db


def delete(monkeypatch, db, headers=AUTH, *, expect_change=False, **options):
    app = build(db, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    before = deepcopy((db.comment.docs, db.comment_like.docs, db.video.docs))
    response = backend_scf.main_handler({
        "httpMethod": "DELETE", "path": "/api/v1/comments/root",
        "headers": {"Host": "serverless.oneclick.video", **headers},
    }, None)
    status = response["statusCode"]
    body = json.loads(response["body"]) if status in (200, 401) else response["body"]
    if not expect_change:
        assert (db.comment.docs, db.comment_like.docs, db.video.docs) == before
    if status == 403:
        runtime.assert_not_called()
    return status, body


@pytest.mark.parametrize("uploader", [False, True])
def test_delete(monkeypatch, db, uploader):
    if uploader:
        db.video.docs[0]["uploaderId"] = USER
        db.comment.docs[0]["userId"] = "author"
    assert delete(monkeypatch, db, expect_change=True, comment_writes=True) == (200, SUCCESS)
    assert [row["_id"] for row in db.comment.docs] == ["other"]
    assert db.comment_like.docs == [{"commentId": "other"}]
    assert db.video.docs[0]["commentCount"] == 1


@pytest.mark.parametrize(("user_id", "code", "message"), [
    (USER, 1, "无权删除此评论"), (None, 15, "用户未登录"), ("missing", 14, "用户不存在"),
])
def test_rejected(monkeypatch, db, user_id, code, message):
    db.comment.docs[0]["userId"] = "author"
    db.oAuthToken.docs[0]["userId"] = user_id
    assert delete(monkeypatch, db, comment_writes=True) == (200, dict(code=code, message=message, data=None))


def test_missing_bearer(monkeypatch, db):
    assert delete(monkeypatch, db, {}, comment_writes=True) == (
        401, {"code": 401, "message": "Missing or invalid Authorization header"})


@pytest.mark.parametrize("options", [{}, {"comment_writes": False}])
def test_disabled(monkeypatch, db, options):
    assert delete(monkeypatch, db, **options)[0] == 404


def test_preview(monkeypatch, db):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    assert delete(monkeypatch, db, comment_writes=True) == (403, "Read-only preview")
