import json
from dataclasses import replace
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId
from starlette.testclient import TestClient
from test_developer_apps import FIXTURES, NOW, Collection, Database
from test_public_video_application import Signer

from video_serverless.adapters.app_tokens import AppTokens
from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application

CONTRACT = json.loads((FIXTURES / "openapi-v1.json").read_text())
ME, PUBLIC = CONTRACT[:2]
VIDEO_ROUTES = {row["source"].rsplit(".", 1)[1]: row for row in CONTRACT
                if row["source"].startswith("ApiVideoController.") and row["method"] == "GET"}
COMMENT_ROUTES = {row["method"]: row for row in CONTRACT if row["source"].startswith("ApiCommentController.")}
USER = ME["success"]["precondition"]["userId"]
APP_A, APP_B = ObjectId(), ObjectId()
USER_ACCESS = ME["success"]["precondition"]["accessToken"]
APP_ACCESS = PUBLIC["success"]["request"]["headers"]["Authorization"].removeprefix("Bearer ")
PUBLIC_PATH = PUBLIC["path"].format(userId=USER)
VIDEOS = "/api/v1/videos"
VIDEO_ID = "video-example"
VIDEO_PATH = f"{VIDEOS}/{VIDEO_ID}"
COMMENTS = VIDEO_PATH + "/comments"


class VideoCursor:
    def __init__(self, rows):
        self.rows = rows

    def sort(self, key, direction=None):
        order = key if direction is None else [(key, direction)]
        for field, ordering in reversed(order):
            self.rows.sort(key=lambda doc: doc[field], reverse=ordering == -1)
        return self

    def skip(self, count):
        self.rows = self.rows[count:]
        return self

    def limit(self, count):
        if count:
            self.rows = self.rows[:count]
        return self

    def __enter__(self):
        return self

    def __iter__(self):
        return iter(self.rows)

    def __exit__(self, *_):
        pass


class VideoCollection(Collection):
    def find(self, query, projection=None):
        return VideoCursor(super().find(query, projection))

    def find_one(self, query, projection=None):
        return next(iter(super().find(query, projection)), None)

    def count_documents(self, query):
        return len(super().find(query))

    def update_one(self, query, update):
        row = self.find_one(query)
        if row is not None:
            for field, amount in update["$inc"].items():
                row[field] = row.get(field, 0) + amount


class OpenAPIDatabase(Database):
    def __missing__(self, key):
        if key in {"video", "transcode", "comment"}:
            self[key] = VideoCollection()
            return self[key]
        return super().__missing__(key)

    def __getattr__(self, name):
        return self[name]


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture
def setup():
    db = OpenAPIDatabase()
    app = build_backend_application(lambda: db, Signer(), profile="prod", local_clock=lambda: NOW,
                                    display_timezone=UTC, worker=1, datacenter=1, video_admin=True)
    assert not db  # Startup does not create OAuth indexes or open a collection.
    app.openapi_users.oauth.clock = lambda: NOW
    app = replace(app, openapi_users=replace(app.openapi_users, comment_commands=replace(
        app.openapi_users.comment_commands, clock=lambda: NOW)))
    db["oAuthApp"].docs.extend([
        {"_id": APP_A, "status": "active", "clientId": "client-a"},
        {"_id": APP_B, "status": "active", "clientId": "client-b"},
    ])
    db["user"].docs.append({"_id": USER, "phone": "00000000000", "token": "ordinary-user-token",
                            "createTime": NOW, "updateTime": NOW, "subscriberCount": None, "videoCount": None})
    db["oAuthToken"].docs.extend([
        dict(accessToken=USER_ACCESS, refreshToken="refresh-only", appId=str(APP_A), userId=USER,
             scopes=[], expiresAt=NOW),
        dict(accessToken=APP_ACCESS, appId=str(APP_B), userId=None, scopes=[], expiresAt=NOW),
    ])
    with TestClient(create_user_asgi(app)) as client:
        yield client, db


def insert_video(db, video_id=VIDEO_ID, **extra):
    db.video.docs.append({"_id": video_id, "uploaderId": USER, "visibility": "PUBLIC", "videoType": "USER_UPLOAD",
                          "title": "Example", "description": "Example", "status": "READY", "createTime": NOW,
                          "watch": {"watchCount": None}, **extra})


@pytest.mark.parametrize(("method", "outcome"), [
    ("GET", "success"), ("GET", "failure"), ("POST", "success"), ("POST", "failure"), ("POST", "appOnlyFailure"),
])
def test_comment_java_contract(setup, method, outcome):
    client, db = setup
    insert_video(db)
    sample = COMMENT_ROUTES[method][outcome]
    request = sample["request"]
    db.user.docs[0]["phone"] = None
    db.comment.new_id = lambda: "comment-example"
    response = client.request(method, COMMENTS, headers=request.get("headers"), json=request.get("json"))
    assert response.status_code == sample["response"]["status"]
    assert response.json() == sample["response"]["body"]
    written = int(method == "POST" and outcome == "success")
    assert len(db.comment.docs) == db.video.docs[0].get("commentCount", 0) == written


def test_comment_reply_keeps_target_user_and_flattens_to_root(setup):
    client, db = setup
    insert_video(db, visibility="UNLISTED", uploaderId="another-user", apiAppId=str(APP_B))
    db.user.docs[0].update(nickname="Author", avatarUrl="https://example.invalid/avatar")
    response = client.post(COMMENTS, headers=bearer(USER_ACCESS), json={"content": "  Root  ", "parentId": ""})
    root = response.json()["data"]
    db.comment.docs.append({"_id": "existing-reply", "videoId": VIDEO_ID, "parentId": root["id"],
                            "userId": "reply-user", "userPhone": "00000000001", "userNickname": "Reply"})
    reply = client.post(COMMENTS, headers=bearer(USER_ACCESS),
                        json={"content": "  Reply to reply  ", "parentId": "existing-reply"}).json()["data"]
    assert ObjectId.is_valid(root["id"]) and ObjectId.is_valid(reply["id"])
    assert (reply["content"], reply["parentId"], reply["replyToUserId"]) == ("Reply to reply", root["id"], "reply-user")
    assert (reply["replyToUserPhone"], reply["replyToUserNickname"]) == ("00000000001", "Reply")
    page = client.get(COMMENTS, headers=bearer(APP_ACCESS)).json()["data"]
    assert page["list"] == [root | {"replyCount": 1}]
    assert (root["userPhone"], root["userNickname"], root["userAvatarUrl"]) == (
        "00000000000", "Author", "https://example.invalid/avatar",
    )
    assert db.video.docs[0]["commentCount"] == 2
    assert client.head(COMMENTS, headers=bearer(APP_ACCESS)).content == b""
    assert client.options(COMMENTS, headers=bearer(APP_ACCESS)).headers["Allow"] == "GET,HEAD,POST,OPTIONS"


def test_comment_private_video_requires_its_owner(setup):
    client, db = setup
    insert_video(db, visibility="PRIVATE", uploaderId="another-user")
    db.comment.docs.append({"_id": "private-comment", "videoId": VIDEO_ID, "createTime": NOW})
    expected = {"code": 1, "message": "该视频为私密视频", "data": None}
    for token in (APP_ACCESS, USER_ACCESS):
        response = client.get(COMMENTS, headers=bearer(token))
        assert response.status_code == 200 and response.json() == expected
    assert client.post(COMMENTS, headers=bearer(USER_ACCESS), json={"content": "Hidden"}).json() == expected
    assert len(db.comment.docs) == 1 and "commentCount" not in db.video.docs[0]
    db.video.docs[0]["uploaderId"] = USER
    assert client.get(COMMENTS, headers=bearer(USER_ACCESS)).json()["data"]["total"] == 1
    assert client.post(COMMENTS, headers=bearer(USER_ACCESS), json={"content": "Owner"}).json()["code"] == 0


@pytest.mark.parametrize("parent_id", ["missing", "hidden-root", "cross-video-root", "bad-reply", "orphan-reply"])
def test_comment_inaccessible_parent_leaves_all_rows_and_counts_unchanged(setup, parent_id):
    client, db = setup
    insert_video(db, commentCount=2)
    insert_video(db, "hidden", visibility="PRIVATE", uploaderId="another-user")
    insert_video(db, "other")
    db.comment.docs.extend([
        {"_id": "hidden-root", "videoId": "hidden", "replyCount": 0},
        {"_id": "cross-video-root", "videoId": "other", "replyCount": 0},
        {"_id": "bad-reply", "videoId": VIDEO_ID, "parentId": "hidden-root"},
        {"_id": "orphan-reply", "videoId": VIDEO_ID, "parentId": "missing"},
    ])
    before_comments = [row.copy() for row in db.comment.docs]
    before_videos = [row.copy() for row in db.video.docs]
    response = client.post(COMMENTS, headers=bearer(USER_ACCESS), json={"content": "Reply", "parentId": parent_id})
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": "父评论不存在", "data": None}
    assert db.comment.docs == before_comments and db.video.docs == before_videos


def test_comment_missing_user_video_and_inactive_app(setup):
    client, db = setup
    headers = bearer(USER_ACCESS)
    assert client.post(COMMENTS, headers=headers, json={"content": ""}).json() == {
        "code": 22, "message": "视频不存在", "data": None,
    }
    assert client.get(COMMENTS, headers=bearer(APP_ACCESS)).json()["code"] == 22
    db.user.docs.clear()
    assert client.post(COMMENTS, headers=headers, json={"content": "Missing user"}).json() == {
        "code": 14, "message": "用户不存在", "data": None,
    }
    db.oAuthApp.docs[0]["status"] = "inactive"
    response = client.post(COMMENTS, headers=headers, json={"content": "Inactive app"})
    assert response.status_code == 403
    assert response.json() == {"code": 403, "message": "OAuth application is not active"}
    assert not db.comment.docs


@pytest.mark.parametrize(("body", "message"), [
    ({}, "评论内容不能为空"),
    ({"content": " \t\n"}, "评论内容不能为空"),
    ({"content": " " + "😀" * 1000}, "评论内容不能超过2000字"),
    ({"content": {"value": "Not a string"}}, "未知错误"),
])
def test_comment_create_validates_dto_and_untrimmed_utf16_length(setup, body, message):
    client, db = setup
    insert_video(db)
    response = client.post(COMMENTS, headers=bearer(USER_ACCESS), json=body)
    assert response.status_code == 200 and response.json() == {"code": 1, "message": message, "data": None}
    assert not db.comment.docs and "commentCount" not in db.video.docs[0]


@pytest.mark.parametrize(("page", "size", "limit", "pages", "start", "end"), [
    (1, 100, 50, 2, 50, 52),
    (2, 100, 50, 2, 52, 52),
    (-1, 20, 20, 3, 0, 20),
    (2**31 - 1, 20, 20, 3, 0, 20),
    (0, 0, 0, 2**31 - 1, 0, 52),
    (0, -2, -2, -26, 0, 52),
])
def test_comment_page_spring_boundaries(setup, page, size, limit, pages, start, end):
    client, db = setup
    insert_video(db)
    db.comment.docs.extend({"_id": f"comment-{i}", "videoId": VIDEO_ID, "createTime": NOW - timedelta(seconds=i)}
                           for i in range(52))
    response = client.get(COMMENTS, headers=bearer(APP_ACCESS), params={"page": page, "pageSize": size})
    data = response.json()["data"]
    assert {key: value for key, value in data.items() if key != "list"} == {
        "total": 52, "totalPages": pages, "currentPage": page, "pageSize": limit,
    }
    assert [row["id"] for row in data["list"]] == [f"comment-{i}" for i in range(start, end)]


def test_comment_sort_only_recognizes_like_count(setup):
    client, db = setup
    insert_video(db)
    db.comment.docs.extend({"_id": f"comment-{i}", "videoId": VIDEO_ID, "likeCount": likes,
                            "createTime": NOW - timedelta(seconds=i)} for i, likes in enumerate((0, 5, 5)))
    for sort, order in (("likeCount", [1, 2, 0]), ("hot", [0, 1, 2])):
        page = client.get(COMMENTS, headers=bearer(APP_ACCESS), params={"sortBy": sort}).json()["data"]
        assert [row["id"] for row in page["list"]] == [f"comment-{i}" for i in order]


@pytest.mark.parametrize("route_name,outcome", [
    ("listVideos", "success"), ("listVideos", "failure"), ("listVideos", "appOnlyFailure"),
    ("getVideo", "success"), ("getVideo", "failure"),
    ("getTranscodeStatus", "success"), ("getTranscodeStatus", "failure"),
    ("getPlayUrl", "success"), ("getPlayUrl", "failure"),
])
def test_video_java_contract(setup, route_name, outcome):
    client, db = setup
    route = VIDEO_ROUTES[route_name]
    sample = route[outcome]
    if route_name != "listVideos":
        extra = {}
        if route_name == "getPlayUrl" and outcome == "success":
            data = sample["response"]["body"]["data"]
            extra["watch"] = {key: data[key] for key in ("watchId", "watchUrl", "shortUrl")}
        insert_video(db, **extra)
    request = sample["request"]
    response = client.get(route["path"].format(videoId=VIDEO_ID), headers=request.get("headers", {}))
    assert response.status_code == sample["response"]["status"]
    assert response.json() == sample["response"]["body"]


def test_video_list_uses_unclamped_offset_and_legacy_video_vo(setup):
    client, db = setup
    db.cover.docs.append({"_id": "cover", "key": "fixture/cover"})
    for index in range(103):
        insert_video(db, f"video-{index}", createTime=NOW - timedelta(seconds=index),
                     visibility=("PRIVATE", "PUBLIC", "UNLISTED")[index % 3], apiAppId=str(APP_B),
                     status="CREATED", coverId="cover", videoType="YOUTUBE", youTube={"publishTime": NOW})
    insert_video(db, "foreign-video", uploaderId="another-user", createTime=NOW + timedelta(seconds=1))
    headers = bearer(USER_ACCESS)
    data = client.get(VIDEOS, headers=headers, params={"userId": "another-user", "keyword": "ignored"}).json()["data"]
    assert data["total"] == 103
    assert [row["id"] for row in data["list"]] == [f"video-{i}" for i in range(20)]
    row = data["list"][0]
    assert row["visibility"] == "PRIVATE" and row["status"] == "CREATED"
    assert all(row[field] is None for field in ("userId", "type", "uploaderId", "uploaderName", "uploaderAvatarUrl",
                                              "youtubePublishTime"))
    assert row["youtubePublishTimeString"] == "2024-01-02 03:04:05"
    assert row["coverUrl"] == "https://example.invalid/fixture-cover"

    for params, expected in (({"page": 2, "size": 101}, ["video-101", "video-102"]),
                             ({"page": 0, "size": 1}, ["video-0"]),
                             ({"page": 2**31 - 1, "size": 2}, ["video-0", "video-1"]),
                             ({"page": 105, "size": 1}, [])):
        data = client.get(VIDEOS, headers=headers, params=params).json()["data"]
        assert data["total"] == 103
        assert [row["id"] for row in data["list"]] == expected
    assert len(client.get(VIDEOS, headers=headers, params={"size": 200}).json()["data"]["list"]) == 100
    assert len(client.get(VIDEOS, headers=headers, params={"size": 0}).json()["data"]["list"]) == 103
    assert client.get(VIDEOS, headers=headers, params={"page": "bad"}).json()["code"] == 1


def test_video_scope_and_cross_app_visibility_follow_java(setup):
    client, db = setup
    insert_video(db, visibility="PRIVATE", apiAppId=str(APP_A))
    db["oAuthToken"].docs[1]["scopes"] = ["unrelated:read"]
    headers = {**bearer(APP_ACCESS), "X-App-Id": str(APP_A), "token": "ordinary-user-token"}
    for path in (VIDEO_PATH, VIDEO_PATH + "/transcode", VIDEO_PATH + "/play"):
        assert client.get(path, headers=headers).json()["code"] == 0
    assert client.get(VIDEO_PATH, headers=headers).json()["data"]["visibility"] == "PRIVATE"
    assert client.get(VIDEOS, headers=headers).json()["code"] == 15
    db["oAuthToken"].docs[1]["userId"] = "another-user"
    assert client.get(VIDEOS, headers=headers).json() == {"code": 14, "message": "用户不存在", "data": None}
    db.user.docs.append({"_id": "another-user"})
    assert client.get(VIDEOS, headers=headers).json()["data"] == {"list": [], "total": 0}
    db["oAuthToken"].docs[1]["userId"] = USER
    assert client.get(VIDEOS, headers=headers).json()["data"]["list"][0]["id"] == VIDEO_ID
    assert client.get("/video/getVideoDetail", params={"videoId": VIDEO_ID}).json()["code"] == 1
    db["oAuthApp"].docs[1]["status"] = "inactive"
    response = client.get(VIDEO_PATH, headers=headers)
    assert response.status_code == 403
    assert response.json() == {"code": 403, "message": "OAuth application is not active"}


def test_video_transcode_queries_video_id_and_returns_java_entity_fields(setup):
    client, db = setup
    insert_video(db, transcodeIds=["wrong-lane"])
    lane_id = ObjectId()
    db.transcode.docs.extend([
        {"_id": lane_id, "videoId": VIDEO_ID, "createTime": NOW, "finishTime": NOW,
         "provider": "ALIYUN_CLOUD_FUNCTION_TRANSCODE_GPU", "currentProvider": "ALIYUN_MPS_TRANSCODE",
         "resolution": "720p", "status": "TranscodeFail", "result": {"JobId": "fixture-job"},
         "m3u8Key": "fixture/master.m3u8", "internalField": "ignored"},
        {"_id": "older-lane", "videoId": VIDEO_ID, "status": "FINISHED", "provider": "LOCAL_TRANSCODE"},
        {"_id": "wrong-lane", "videoId": "another-video"},
    ])
    headers = bearer(APP_ACCESS)
    first, second = client.get(VIDEO_PATH + "/transcode", headers=headers).json()["data"]
    assert first == {
        "id": str(lane_id), "videoId": VIDEO_ID, "userId": None, "jobId": None,
        "provider": "ALIYUN_CLOUD_FUNCTION_TRANSCODE_GPU", "currentProvider": "ALIYUN_MPS_TRANSCODE",
        "activeProvider": "ALIYUN_MPS_TRANSCODE", "status": "TranscodeFail", "resolution": "720p",
        "createTime": "2024-01-02T03:04:05.000Z", "finishTime": "2024-01-02T03:04:05.000Z",
        "width": None, "height": None, "averageBitrate": None, "maxBitrate": None, "sourceKey": None,
        "m3u8Key": "fixture/master.m3u8", "result": {"JobId": "fixture-job"}, "m3u8Content": None,
        "tsFileIds": None, "taskId": None, "fallbackCount": None, "errorMessage": None,
        "actualWidth": None, "actualHeight": None, "actualFrameRate": None, "actualDynamicRange": None,
        "actualCodecs": None, "finishStatus": True, "successStatus": False,
    }
    assert second["id"] == "older-lane" and second["finishStatus"] and second["successStatus"]
    for path in ("/missing", "/missing/transcode", "/missing/play"):
        response = client.get(VIDEOS + path, headers=headers)
        assert response.status_code == 200
        assert response.json() == {"code": 22, "message": "视频不存在", "data": None}


def test_video_play_keeps_status_when_watch_is_null(setup):
    client, db = setup
    video_id = ObjectId()
    insert_video(db, video_id, watch=None, status="CREATED")
    path = f"{VIDEOS}/{video_id}"
    headers = bearer(APP_ACCESS)
    assert client.get(path + "/play", headers=headers).json()["data"] == {
        "videoId": str(video_id), "status": "CREATED",
    }
    assert client.get(path, headers=headers).json()["code"] == 1
    assert client.head(path + "/play", headers=headers).content == b""
    assert client.get(path + "/unknown", headers=headers).status_code == 404


@pytest.mark.parametrize("route,outcome", [
    (ME, "success"), (ME, "failure"), (ME, "appOnlyFailure"),
    (PUBLIC, "success"), (PUBLIC, "failure"), (PUBLIC, "unknownAccess"), (PUBLIC, "inactiveApp"),
])
def test_java_contract(setup, route, outcome):
    client, db = setup
    if outcome == "unknownAccess":
        db["oAuthToken"].docs[1]["expiresAt"] = NOW - timedelta(milliseconds=1)
    if outcome == "inactiveApp":
        db["oAuthApp"].docs[1]["status"] = "suspended"
    sample = route[outcome]
    request = sample["request"]
    path = route["path"].format(**request.get("path", {}))
    headers = request.get("headers", {})
    if outcome == "appOnlyFailure":
        headers = {**headers, "token": "ordinary-user-token"}
    # Neither route binds query parameters, including pagination or a replacement user ID.
    response = client.get(path, headers=headers, params={"userId": "other", "page": "bad"})
    assert response.status_code == sample["response"]["status"]
    assert response.json() == sample["response"]["body"]


@pytest.mark.parametrize("route", [ME["path"], PUBLIC_PATH, VIDEOS, VIDEO_PATH, VIDEO_PATH + "/transcode",
                                   VIDEO_PATH + "/play"])
def test_other_token_types_are_not_oauth_access_tokens(setup, route):
    client, _ = setup
    now = int(NOW.timestamp())
    account = SimpleNamespace(id="developer-a", email="developer@example.org")
    account_jwt = AccountTokens(b"fixture-only").issue(account, now)
    app_jwt = AppTokens("fixture-only").issue(str(APP_A), USER, now)
    for wrong_token in (account_jwt, app_jwt, "refresh-only", "ordinary-user-token"):
        response = client.get(route, headers=bearer(wrong_token))
        assert response.status_code == 401
        assert response.json() == {"code": 401, "message": "Invalid or expired access token"}
    response = client.get(route, headers={"token": "ordinary-user-token", "Authorization": "bearer " + USER_ACCESS})
    assert response.status_code == 401
    assert response.json() == {"code": 401, "message": "Missing or invalid Authorization header"}


def test_access_is_scoped_to_token_app_but_public_lookup_is_global(setup):
    client, db = setup
    db["oAuthToken"].docs[1].update(userId="another-user", scopes=["unrelated:read"])
    db["user"].docs.append(dict(_id="another-user", phone="123456", createTime=NOW, updateTime=NOW))
    headers = {**bearer(APP_ACCESS), "X-App-Id": str(APP_A), "token": "ordinary-user-token"}
    assert client.get(ME["path"], headers=headers).json()["data"]["id"] == "another-user"
    assert client.get(PUBLIC_PATH, headers=headers).json() == PUBLIC["success"]["response"]["body"]
    db["oAuthApp"].docs.pop(1)
    for route in (ME["path"], PUBLIC_PATH):
        response = client.get(route, headers=headers)
        assert response.status_code == 403
        assert response.json() == {"code": 403, "message": "OAuth application is not active"}
    assert client.get(ME["path"], headers=bearer(USER_ACCESS)).json()["data"]["id"] == USER


@pytest.mark.parametrize("phone,masked", [(None, None), ("123456", "123456"), ("1234567", "123****4567"),
                                         ("12😀345", "12\ud83d****\ude00345")])
def test_current_user_masks_a_snapshot(setup, phone, masked):
    client, db = setup
    user = db["user"].docs[0]
    user["phone"] = phone
    response = client.get(ME["path"], headers=bearer(USER_ACCESS))
    assert response.status_code == 200
    assert response.json()["data"] == {
        **ME["success"]["response"]["body"]["data"], "phone": masked,
    }
    assert user["phone"] == phone and user["token"] == "ordinary-user-token"


def test_path_binding_missing_user_and_unmapped_collection(setup):
    client, db = setup
    user_id = ObjectId()
    db["user"].docs[0]["_id"] = user_id
    assert client.get(f"/api/v1/users/{user_id}", headers=bearer(APP_ACCESS)).json()["data"]["id"] == str(user_id)
    for path in (ME["path"], PUBLIC_PATH):
        response = client.get(path, headers=bearer(USER_ACCESS))
        assert response.status_code == 200
        assert response.json() == {"code": 14, "message": "用户不存在", "data": None}
    for method in ("GET", "POST"):
        assert client.request(method, "/api/v1/users", headers=bearer(USER_ACCESS)).status_code == 404
    assert client.post(PUBLIC_PATH, headers=bearer(USER_ACCESS)).json()["code"] == 1
    assert len(db["user"].docs) == 1
