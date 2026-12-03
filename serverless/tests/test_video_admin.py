"""HTTP and BSON regression tests against an isolated Mongo database."""

from datetime import UTC, datetime

import pytest
from bson import ObjectId
from bson.int64 import Int64
from starlette.testclient import TestClient
from test_playlist_crud import mongo as mongo
from test_user_mongo_reads import golden_document
from test_watch_info import Urls

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.video_admin_application import DELETE, DETAIL, INFO, SETTINGS


@pytest.fixture
def api(mongo):
    db = mongo
    db.video.delete_many({})
    db.user.delete_many({})
    for name in ("owner", "other"):
        db.user.insert_one(golden_document() | {"_id": name, "token": name})
    key = ObjectId()
    db.video.insert_one({"_id": key, "uploaderId": "owner", "ownerId": "other", "visibility": "PRIVATE",
                         "title": "first", "description": "keep", "status": "READY", "watch": {"extra": True},
                         "future": {"number": Int64(9)}, "mediaInfo": {"duration": Int64(50)}})
    app = build_backend_application(lambda: db, Urls(), profile="prod", local_clock=datetime.now,
                                    display_timezone=UTC, worker=1, datacenter=1, video_admin=True)
    with TestClient(create_user_asgi(app)) as client:
        yield client, db.video, key


def test_partial_metadata_and_visibility(api):
    client, videos, key = api
    response = client.post(INFO, headers={"token": "owner"}, json={
        "id": str(key), "visibility": "UNLISTED", "tags": ["tag"], "status": "FAILED", "ownerId": "changed"})
    data = response.json()["data"]
    assert data["id"] == str(key) and data["title"] == "first" and data["description"] == "keep"
    assert data["tags"] == ["tag"] and data["visibility"] == "UNLISTED" and "future" not in data
    stored = videos.find_one({"_id": key})
    assert stored["ownerId"] == "other" and stored["status"] == "READY"
    assert isinstance(stored["future"]["number"], Int64)
    assert client.get(DETAIL, params={"videoId": str(key)}).json()["data"]["duration"] == 50


@pytest.mark.parametrize("route,id_field", [(INFO, "id"), (SETTINGS, "videoId")])
def test_cross_user_write_denied(api, route, id_field):
    client, videos, key = api
    before = videos.find_one()
    fields = {id_field: str(key), "visibility": "PUBLIC", "showWatchCount": False}
    assert client.post(route, json=fields).status_code == 401
    assert client.post(route, json=fields, headers={"token": "other"}).json()["code"] == 23
    assert videos.find_one() == before


def test_private_detail_and_partial_watch_settings(api):
    client, videos, key = api
    for headers in ({}, {"token": "other"}):
        denied = client.get(DETAIL, params={"videoId": str(key)}, headers=headers).json()
        assert denied["code"] == 1 and denied["data"] is None
    headers = {"token": "owner"}
    detail = client.get(DETAIL, params={"videoId": str(key)}, headers=headers).json()["data"]
    assert detail["userId"] == "owner" and detail["visibility"] == "PRIVATE"
    assert client.post(SETTINGS, json={"videoId": str(key), "showWatchCount": False},
                       headers=headers).json() == {"code": 0, "data": None, "message": "success"}
    assert videos.find_one()["watch"] == {"extra": True, "showWatchCount": False}
    assert client.get(DETAIL, params={"videoId": "absent"}).json()["code"] == 22


def test_conditional_update_rejects_ownership_change():
    from video_serverless.business.video_admin import VideoAdmin
    from video_serverless.business.video_status import VideoStatusError

    class TransferredVideo:
        owner = "first"

        def find(self, video_id):
            return {"uploaderId": self.owner}

        def update_owned(self, video_id, uploader_id, fields):
            assert (video_id, uploader_id, fields) == ("v", "first", {"title": "new"})
            self.owner = "second"
            return None

    with pytest.raises(VideoStatusError) as denied:
        VideoAdmin(TransferredVideo()).update("v", "first", {"title": "new"}, watch_settings=False)
    assert denied.value.code == 23


def test_invalid_metadata_is_atomic(api):
    client, videos, key = api
    before = videos.find_one()
    for fields in ({"category": "unknown"}, {"visibility": "unknown"}, {"tags": {"bad": True}}):
        result = client.post(INFO, headers={"token": "owner"},
                             json={"id": str(key), "title": "changed", **fields})
        assert result.json()["code"] == 1
        assert videos.find_one() == before


def test_routes_default_off(mongo):
    app = build_backend_application(lambda: mongo, Urls(), profile="prod", local_clock=datetime.now,
                                    display_timezone=UTC, worker=1, datacenter=1)
    with TestClient(create_user_asgi(app)) as client:
        for path in (DETAIL, INFO, SETTINGS, DELETE):
            assert path not in app.routing.methods
            assert client.request("GET" if path in {DETAIL, DELETE} else "POST", path).status_code == 404


def test_metadata_only_assembly_keeps_delete_unavailable(api):
    client, videos, key = api
    result = client.get(DELETE, params={"videoId": str(key)}, headers={"token": "owner"})
    assert result.status_code == 404 and videos.find_one({"_id": key})
