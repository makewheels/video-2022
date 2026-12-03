"""M122 through the backend dispatcher and the ASGI HTTP adapter."""

from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId
from starlette.testclient import TestClient
from test_user_mongo_reads import isolated_database as isolated_database
from test_watch_info import Urls

from video_serverless import backend_bootstrap
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.ports.comment_reads import CommentVideo
from video_serverless.ports.users import UserSnapshot

NOW = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
PATH = "/api/v1/videos/public/comments"
PRIVATE = "/api/v1/videos/private/comments"


def bearer(name):
    return {"Authorization": f"Bearer {name}"}


def backend(provider, *, reads=True, writes=True):
    return backend_bootstrap.build_backend_application(
        provider, Urls(), profile="prod", local_clock=lambda: NOW, display_timezone=UTC, worker=1, datacenter=1,
        public_comment_reads=reads, comment_writes=writes,
    )


class FixtureStore:
    def __init__(self):
        self.videos = {"public": CommentVideo("owner", "PUBLIC"), "private": CommentVideo("owner", "PRIVATE"),
                       "link": CommentVideo("owner", "UNLISTED")}
        self.comments = {
            "old": {"id": "old", "videoId": "public", "userId": "owner", "userPhone": "00000000001",
                    "userNickname": "owner", "likeCount": 4, "replyCount": 1, "createTime": NOW - timedelta(days=1)},
            "new": {"id": "new", "videoId": "public", "likeCount": 1, "createTime": NOW, "parentId": None},
            "reply": {"id": "reply", "videoId": "public", "parentId": "old", "userId": "viewer",
                      "userPhone": "00000000002", "userNickname": "viewer", "likeCount": 9, "createTime": NOW},
            "hidden": {"id": "hidden", "videoId": "private", "userId": "owner",
                       "likeCount": 0, "replyCount": 0, "createTime": NOW},
            "link-to-hidden": {"id": "link-to-hidden", "videoId": "public", "parentId": "hidden"},
            "empty-parent": {"id": "empty-parent", "videoId": "public", "parentId": ""},
        }
        self.effects = []
        self.pages = []

    def by_access(self, access_token):
        if access_token not in {"app", "owner", "viewer", "gone", "expired", "inactive"}:
            return None
        expiry = datetime(2000 if access_token == "expired" else 2099, 1, 1, tzinfo=UTC)
        return {"appId": "disabled" if access_token == "inactive" else "active", "expiresAt": expiry,
                "userId": None if access_token == "app" else access_token, "scopes": []}

    def app_by_id(self, app_id):
        return {"status": app_id, "clientId": "test-client"}

    def find_by_id(self, user_id):
        return UserSnapshot(user_id, phone="00000000002", nickname=user_id) if user_id != "gone" else None

    def find_by_token(self, token):
        return self.find_by_id(token)

    def save(self, entry):
        if hasattr(entry, "metadata"):
            assert entry.metadata.first_header("Authorization") is None

    def comment_video(self, video_id):
        return self.videos.get(video_id)

    def video_exists(self, video_id):
        return video_id in self.videos

    def count_top(self, video_id):
        return len(self._top(video_id))

    def _top(self, video_id):
        return [row for row in self.comments.values() if row["videoId"] == video_id and row.get("parentId") is None]

    def top(self, video_id, skip, limit, sort_by):
        self.pages.append((skip, limit, sort_by))
        rows = sorted(self._top(video_id), key=lambda row: (
            row["likeCount"] if sort_by == "likeCount" else 0, row["createTime"]), reverse=True)
        skip = max(skip, 0)
        return tuple(rows[skip:skip + limit] if limit > 0 else rows[skip:])

    def comment(self, comment_id):
        return self.comments.get(comment_id)

    def increment_replies(self, comment_id, delta):
        self.effects.append(("replies", comment_id, delta))

    def create_comment(self, row):
        self.effects.append(("create", row))
        return "created"

    def increment_video_comments(self, video_id, delta):
        self.effects.append(("video", video_id, delta))


@pytest.fixture
def api(monkeypatch):
    store = FixtureStore()
    for adapter in ("MongoOAuthAccess", "MongoCommentReads", "MongoCommentWrites", "MongoUserReads"):
        monkeypatch.setattr(backend_bootstrap, adapter, lambda _: store)
    for adapter in ("MongoExceptionJournal", "MongoRequestJournal", "MongoUserReads"):
        monkeypatch.setattr("video_serverless.user_bootstrap." + adapter, lambda _: store)

    def unused_database():
        pytest.fail("The stubbed application should not open a database")

    with TestClient(create_user_asgi(backend(unused_database))) as client:
        yield client, store


def test_list_keeps_java_fields_ordering_and_app_only_access(api):
    client, _ = api
    response = client.get(PATH, headers=bearer("app"), params={"sortBy": "likeCount"})
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/json"
    assert response.json() == {"code": 0, "message": "success", "data": {
        "list": [
            {"id": "old", "videoId": "public", "userId": "owner", "userPhone": "00000000001",
             "userNickname": "owner", "likeCount": 4, "replyCount": 1, "createTime": "2026-12-03T08:00:00.000Z"},
            {"id": "new", "videoId": "public", "likeCount": 1, "createTime": "2026-12-04T08:00:00.000Z",
             "parentId": None},
        ],
        "total": 2, "currentPage": 0, "pageSize": 20, "totalPages": 1,
    }}
    assert client.head(PATH, headers=bearer("app")).content == b""


@pytest.mark.parametrize(("params", "page", "size", "pages", "ids", "skip"), [
    ({}, 0, 20, 1, ["new", "old"], 0),
    ({"page": "1", "pageSize": "1"}, 1, 1, 2, ["old"], 1),
    ({"page": "2", "pageSize": "1"}, 2, 1, 2, [], 2),
    ({"pageSize": "100", "sortBy": "hot"}, 0, 50, 1, ["new", "old"], 0),
    ({"pageSize": "0"}, 0, 0, 2**31 - 1, ["new", "old"], 0),
    ({"page": "-2", "pageSize": "1"}, -2, 1, 2, ["new"], -2),
    ({"pageSize": "-1"}, 0, -1, -2, ["new", "old"], 0),
    ({"page": str(2**31 - 1), "pageSize": "2"}, 2**31 - 1, 2, 1, ["new", "old"], -2),
    ({"page": "", "pageSize": ""}, 0, 20, 1, ["new", "old"], 0),
])
def test_paging_edges(api, params, page, size, pages, ids, skip):
    client, store = api
    data = client.get(PATH, headers=bearer("app"), params=params).json()["data"]
    assert data == {"list": data["list"], "total": 2, "currentPage": page, "pageSize": size, "totalPages": pages}
    assert [row["id"] for row in data["list"]] == ids
    assert store.pages == [(skip, size, params.get("sortBy", "createTime"))]


def test_empty_page_and_invalid_integer(api):
    client, store = api
    data = client.get("/api/v1/videos/link/comments", headers=bearer("app"), params={"pageSize": 0}).json()["data"]
    assert data == {"list": [], "total": 0, "currentPage": 0, "pageSize": 0, "totalPages": 0}
    for value in ("bad", str(2**31)):
        assert client.get(PATH, headers=bearer("app"), params={"page": value}).json() == {
            "code": 1, "message": "未知错误", "data": None}
    assert store.pages == [(0, 0, "createTime")]


@pytest.mark.parametrize(("headers", "status", "message"), [
    ({}, 401, "Missing or invalid Authorization header"),
    ({"token": "owner"}, 401, "Missing or invalid Authorization header"),
    ({"Authorization": "bearer owner"}, 401, "Missing or invalid Authorization header"),
    (bearer("unknown"), 401, "Invalid or expired access token"),
    (bearer("expired"), 401, "Invalid or expired access token"),
    (bearer("inactive"), 403, "OAuth application is not active"),
])
def test_oauth_errors_precede_binding_and_video_lookup(api, headers, status, message):
    client, store = api
    for response in (client.get(PATH, headers=headers), client.post(PATH, headers=headers, content=b"bad")):
        assert response.status_code == status
        assert response.headers["Content-Type"] == "application/json;charset=UTF-8"
        assert response.json() == {"code": status, "message": message}
    assert not store.effects
    assert not store.pages


def test_visibility_and_user_errors(api):
    client, store = api
    private = {"code": 1, "message": "该视频为私密视频", "data": None}
    for name in ("app", "viewer"):
        assert client.get(PRIVATE, headers=bearer(name) | {"token": "owner"}).json() == private
    assert client.post(PRIVATE, headers=bearer("viewer"), json={"content": "valid"}).json() == private
    for name, code, message in (("app", 15, "用户未登录"), ("gone", 14, "用户不存在")):
        response = client.post(PRIVATE, headers=bearer(name), json={"content": "valid"})
        assert response.status_code == 200
        assert response.json() == {"code": code, "message": message, "data": None}
    missing = "/api/v1/videos/missing/comments"
    expected = {"code": 22, "message": "视频不存在", "data": None}
    assert client.get(missing, headers=bearer("app")).json() == expected
    assert client.post(missing, headers=bearer("owner"), json={}).json() == expected
    assert not store.effects
    assert not store.pages
    assert client.get(PRIVATE, headers=bearer("owner")).json()["data"]["list"][0]["id"] == "hidden"
    assert client.post(PRIVATE, headers=bearer("owner"), json={"content": "owner"}).json()["code"] == 0


def test_write_path_id_dto_utf16_and_reply_attribution(api):
    client, store = api
    response = client.post(PATH, headers=bearer("viewer"), json={
        "videoId": "private", "userId": "owner", "content": " \t试试  ", "parentId": "reply",
    })
    assert response.status_code == 200
    data = response.json()["data"]
    assert data == {"id": "created", "videoId": "public", "userId": "viewer", "userPhone": "00000000002",
                    "userNickname": "viewer", "userAvatarUrl": None, "content": "试试", "parentId": "old",
                    "replyToUserId": "viewer", "replyToUserPhone": "00000000002", "replyToUserNickname": "viewer",
                    "likeCount": 0, "replyCount": 0, "createTime": data["createTime"], "updateTime": data["updateTime"]}
    assert datetime.fromisoformat(data["createTime"]).tzinfo == UTC
    assert store.effects[0] == ("replies", "old", 1)
    assert store.effects[1][0] == "create"
    assert store.effects[2] == ("video", "public", 1)
    assert client.post(PATH, headers=bearer("viewer"), json={"content": "😀" * 1000}).json()["code"] == 0
    assert client.post(PATH, headers=bearer("viewer"), json={"content": True}).json()["data"]["content"] == "true"


@pytest.mark.parametrize(("body", "message"), [
    ({"content": " \t "}, "评论内容不能为空"),
    ({"content": " " + "😀" * 1000}, "评论内容不能超过2000字"),
    ({"content": "valid", "parentId": " "}, "父评论不存在"),
    ({"content": "valid", "parentId": "hidden"}, "父评论不存在"),
    ({"content": "valid", "parentId": "link-to-hidden"}, "父评论不存在"),
    ({"content": {"value": "only legacy generic binding accepts this"}}, "未知错误"),
])
def test_write_errors_have_no_mutation(api, body, message):
    client, store = api
    response = client.post(PATH, headers=bearer("viewer"), json=body)
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": message, "data": None}
    assert not store.effects


def test_cross_video_reply_to_visible_target_remains_supported(api):
    client, store = api
    response = client.post("/api/v1/videos/link/comments", headers=bearer("viewer"),
                           json={"content": "valid", "parentId": "old"})
    assert response.json()["data"]["parentId"] == "old"
    assert store.effects[-1] == ("video", "link", 1)


@pytest.mark.parametrize(("reads", "writes"), [(False, False), (True, False), (False, True)])
def test_routes_use_existing_flags_and_assemble_lazily(reads, writes):
    def unused_database():
        pytest.fail("Assembly and declined routes must stay lazy")

    with TestClient(create_user_asgi(backend(unused_database, reads=reads, writes=writes))) as client:
        assert client.get(PATH).status_code == (401 if reads else 404)
        assert client.post(PATH).status_code == (401 if writes else 404)
        assert client.delete("/api/v1/comments/unimplemented").status_code == 404


def test_mongo_http_reads_writes_and_journal(isolated_database):
    database = isolated_database
    app_id, owner_id, video_id = (ObjectId() for _ in range(3))
    database.oAuthApp.insert_one({"_id": app_id, "status": "active", "clientId": "mongo-app"})
    database.oAuthToken.insert_one({"appId": str(app_id), "userId": str(owner_id), "accessToken": "mongo-access",
                                    "expiresAt": datetime(2099, 1, 1, tzinfo=UTC)})
    database.user.insert_one({"_id": owner_id, "nickname": "mongo owner", "phone": "00000000003"})
    database.video.insert_one({"_id": video_id, "uploaderId": str(owner_id), "visibility": "PRIVATE"})
    path = f"/api/v1/videos/{video_id}/comments"
    with TestClient(create_user_asgi(backend(lambda: database))) as client:
        first = client.post(path, headers=bearer("mongo-access"), json={"content": "top"}).json()["data"]
        reply = client.post(path, headers=bearer("mongo-access"),
                            json={"content": "reply", "parentId": first["id"]}).json()["data"]
        page = client.get(path, headers=bearer("mongo-access")).json()["data"]
    assert reply["parentId"] == first["id"]
    assert page["list"] == [first | {"replyCount": 1}]
    assert database.video.find_one({"_id": video_id})["commentCount"] == 2
    assert database.requestLog.count_documents({"requestPath": path}) == 3
    assert all(not any(key.lower() == "authorization" for key in row["request"]["headerMap"])
               for row in database.requestLog.find({"requestPath": path}))
    assert set(database.oAuthToken.index_information()) == {"_id_"}
