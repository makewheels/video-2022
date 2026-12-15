"""Offline HTTP checks for the legacy Android user and channel wire contract."""

import json
from datetime import UTC, datetime
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient
from test_user_mongo_reads import golden_document
from test_user_reads import ROOT

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application


@pytest.fixture
def composed():
    database = Mock()
    database.get_collection.side_effect = lambda name, **options: getattr(database, name)
    user = golden_document()
    database.user.find_one.side_effect = lambda query, **options: (
        user if query in ({"token": user["token"]}, {"_id": user["_id"]}) else None
    )
    objects = Mock()
    app = build_backend_application(
        database_provider=lambda: database, urls=objects, profile="prod", local_clock=datetime.now,
        display_timezone=UTC, worker=1, datacenter=1, avatar_objects=objects,
    )
    with TestClient(create_user_asgi(app)) as client:
        yield client, database, objects, user


def test_token_lookup_binds_all_query_values_but_request_identity_uses_first(composed):
    client, database, objects, user = composed
    path = "/user/getUserByToken"
    token = user["token"]
    expected = json.loads((ROOT / "contracts/user-read/token-found.json").read_text())
    response = client.get(path, params={"token": token}, headers={"token": "stale-token"})
    assert {"status": response.status_code, "contentType": response.headers["content-type"],
            "body": response.json()} == expected
    database.user.find_one.reset_mock()

    response = client.get(path, params=[("token", token), ("token", "other")])

    assert response.status_code == 200
    assert response.json() == {"code": 13, "message": "登陆token校验未通过", "data": None}
    assert database.user.find_one.call_args_list == [
        call({"token": token}, max_time_ms=1000),
        call({"token": token + ",other"}, max_time_ms=1000),
    ]
    objects.sign.assert_not_called()


def test_channel_uses_public_avatar_payload_and_binds_repeated_user_id(composed):
    client, database, objects, user = composed
    user["avatarFileId"] = "fixture-avatar"
    database.file.find_one.return_value = {"key": "avatar/fixture-avatar"}
    objects.sign.return_value = "https://example.invalid/signed-avatar.png"
    path = "/user/getChannel"
    user_id = user["_id"]

    response = client.get(path, params={"userId": user_id})

    assert response.status_code == 200
    assert response.json()["data"] == {
        "userId": user_id, "nickname": user["nickname"], "avatarUrl": objects.sign.return_value,
        "bannerUrl": None, "bio": None, "subscriberCount": 12, "videoCount": 7, "isSubscribed": False,
    }
    objects.sign.assert_called_once_with("avatar/fixture-avatar", 86400)
    objects.sign.reset_mock()

    response = client.get(path, params=[("userId", user_id), ("userId", "")])

    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": "用户不存在", "data": None}
    database.user.find_one.assert_called_with({"_id": user_id + ","}, max_time_ms=1000)
    objects.sign.assert_not_called()


def test_android_profile_update_uses_gson_json_and_legacy_headers(composed):
    client, database, objects, user = composed
    path = "/user/updateProfile"
    headers = {"Content-Type": "application/json; charset=UTF-8",
               "clientId": "fixture-client", "sessionId": "fixture-session"}
    content = json.dumps({"nickname": "安卓资料"}, ensure_ascii=False).encode("utf-8")
    denied = client.post(path, content=content, headers=headers)
    assert denied.status_code == 401
    assert denied.json() == {"code": 401, "message": "请先登录"}
    database.user.update_one.assert_not_called()

    headers["token"] = user["token"]
    updated = client.post(path, content=content, headers=headers)
    assert updated.status_code == 200
    assert updated.json() == {"code": 0, "message": "success", "data": None}
    database.user.update_one.assert_called_once()
    args, options = database.user.update_one.call_args
    update_time = args[1]["$set"]["updateTime"]
    assert isinstance(update_time, datetime) and update_time.tzinfo is UTC
    assert args[0] == {"_id": user["_id"]}
    assert args[1] == {"$set": {"nickname": "安卓资料", "bio": None, "updateTime": update_time}}
    assert options == {"upsert": False}

    profile = client.get("/user/getMyProfile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["data"]["token"] is None
    assert profile.json()["data"]["avatarUrl"] == user["avatarUrl"]
    objects.sign.assert_not_called()


@pytest.mark.parametrize("operation", ["getAvatarUploadCredentials", "avatarUploadFinish"])
def test_avatar_route_looks_up_combined_file_id_before_cloud_or_write(composed, operation):
    client, database, objects, user = composed
    avatar = {"_id": "fixture-file", "key": "avatar/fixture-file", "fileType": "AVATAR", "uploaderId": user["_id"]}
    database.file.find_one.side_effect = lambda query: avatar if query == {"_id": avatar["_id"]} else None
    objects.upload_credentials.return_value = None
    objects.exists.return_value = True

    response = client.get(
        "/user/" + operation, params=[("fileId", avatar["_id"]), ("fileId", "other")],
        headers={"token": user["token"]},
    )

    assert response.status_code == 200
    assert response.json() == {"code": 31, "message": "文件不存在", "data": None}
    database.file.find_one.assert_called_once_with({"_id": "fixture-file,other"})
    assert objects.mock_calls == []
    database.user.update_one.assert_not_called()


def test_avatar_write_routes_require_explicit_object_dependency():
    database_provider = Mock(side_effect=AssertionError("Disabled routes must not use Mongo"))
    app = build_backend_application(
        database_provider=database_provider, urls=Mock(), profile="prod", local_clock=datetime.now,
        display_timezone=UTC, worker=1, datacenter=1,
    )
    with TestClient(create_user_asgi(app)) as client:
        for operation in ("createAvatarFile", "getAvatarUploadCredentials", "avatarUploadFinish"):
            assert client.get("/user/" + operation).status_code == 404
    database_provider.assert_not_called()
