from dataclasses import replace
from datetime import UTC
from unittest.mock import MagicMock, Mock

import pytest
from starlette.testclient import TestClient
from test_openapi_users import APP_A, APP_ACCESS, CONTRACT, NOW, USER, USER_ACCESS, OpenAPIDatabase, Signer, bearer

from video_serverless.adapters.mongo_playlists import MongoPlaylists
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.playlists import Playlists
from video_serverless.user_application import UserRequestError

PATH = "/api/v1/playlists"
DETAIL = f"{PATH}/playlist-example"
ROUTES = {row["source"].rsplit(".", 1)[1]: row for row in CONTRACT
          if row["source"].startswith("ApiPlaylistController.")}
PLAYLIST = ROUTES["createPlaylist"]["success"]["response"]["body"]["data"]


@pytest.fixture
def build():
    db = OpenAPIDatabase()
    db["oAuthApp"].docs.append({"_id": APP_A, "status": "active"})
    db["user"].docs.append({"_id": USER, "token": "ordinary-user-token", "createTime": NOW, "updateTime": NOW})
    for token, owner in ((USER_ACCESS, USER), (APP_ACCESS, None), ("missing-user", "missing")):
        db["oAuthToken"].docs.append(dict(accessToken=token, appId=str(APP_A), userId=owner, expiresAt=NOW))

    def factory(**flags):
        app = build_backend_application(lambda: db, Signer(), profile="prod", local_clock=lambda: NOW,
                                        display_timezone=UTC, worker=1, datacenter=1, **flags)
        app.openapi_users.oauth.clock = lambda: NOW
        return app

    return factory


@pytest.fixture
def setup(build):
    app = build(playlist_crud=True)
    assert app.openapi_users.playlists is app.playlists.store
    store = Mock(spec=Playlists)
    app = replace(app, openapi_users=replace(app.openapi_users, playlists=store))
    with TestClient(create_user_asgi(app)) as client:
        yield client, store


def test_playlist_routes_default_off(build):
    with TestClient(create_user_asgi(build())) as client:
        assert client.get(PATH, headers=bearer(USER_ACCESS)).status_code == 404
    with TestClient(create_user_asgi(build(playlist_crud=True))) as client:
        assert client.get(PATH).status_code == 401


@pytest.mark.parametrize(("action", "outcome"), [
    (action, outcome) for action, route in ROUTES.items()
    for outcome in ("success", "failure", "appOnlyFailure") if outcome in route
])
def test_playlist_v1_contract(setup, action, outcome):
    client, store = setup
    route = ROUTES[action]
    sample = route[outcome]
    request = sample["request"]
    expected = sample["response"]
    if outcome == "success":
        data = expected["body"]["data"]
        store.create.return_value = store.by_id.return_value = store.mutate.return_value = data
        store.page.return_value = []
    response = client.request(route["method"], route["path"].format(**request.get("path", {})),
                              headers=request.get("headers"), json=request.get("json"))
    assert (response.status_code, response.json()) == (expected["status"], expected["body"])
    if outcome != "success":
        assert store.mock_calls == []
    elif action == "removeItem":
        store.mutate.assert_called_once_with(
            action="deletePlaylistItem", owner=USER,
            request={"playlistId": "playlist-example", "videoIdList": ["video-example"],
                     "deleteMode": "VIDEO_ID_LIST"})
    elif action == "addItem":
        store.mutate.assert_called_once_with(
            action="addPlaylistItem", owner=USER,
            request={"playlistId": "playlist-example", "videoIdList": ["video-example"],
                     "addMode": "ADD_TO_BOTTOM"}, reject_duplicates=True)
    elif action == "listPlaylists":
        store.page.assert_called_once_with(owner=USER, skip=0, limit=20)
    elif action == "getPlaylist":
        store.by_id.assert_called_once_with(playlist_id="playlist-example", show=True)


def test_playlist_pagination_uses_token_user_and_uncapped_size_for_offset(setup):
    client, store = setup
    store.page.return_value = [PLAYLIST]
    response = client.get(PATH, params={"page": 3, "size": 150, "userId": "other"}, headers=bearer("missing-user"))
    assert response.json()["data"] == [PLAYLIST]
    store.page.assert_called_once_with(owner="missing", skip=300, limit=100)


def test_playlist_patch_dto_cannot_set_owner_visibility_or_id(setup):
    client, store = setup
    store.mutate.return_value = PLAYLIST
    response = client.patch(DETAIL, headers=bearer(USER_ACCESS), json={
        "title": "", "playlistId": "other", "ownerId": "other", "visibility": "PRIVATE"})
    assert response.json()["code"] == 0
    store.mutate.assert_called_once_with(action="updatePlaylist", owner=USER,
                                        request={"playlistId": "playlist-example", "title": "", "description": None})


def test_playlist_create_ignores_fields_outside_java_dto(setup):
    client, store = setup
    store.create.return_value = {**PLAYLIST, "title": None, "description": None}
    response = client.post(PATH, headers=bearer(USER_ACCESS), json={"visibility": "PRIVATE", "ownerId": "other"})
    assert response.json()["data"] == store.create.return_value
    store.create.assert_called_once_with(owner=USER, request={"title": None, "description": None})


def test_playlist_oauth_required_before_store_writes(setup):
    client, store = setup
    response = client.post(PATH, headers={"token": "ordinary-user-token"}, json={"title": "a"})
    assert response.status_code == 401
    response = client.delete(DETAIL, headers=bearer("missing-user"))
    assert response.json() == {"code": 14, "message": "用户不存在", "data": None}
    assert store.mock_calls == []


@pytest.mark.parametrize(("code", "message"), [
    (51, "播放列表不存在"), (52, "播放列表已删除"), (53, "播放列表和用户不匹配"),
])
def test_playlist_mutation_uses_shared_business_errors(setup, code, message):
    client, store = setup
    store.mutate.side_effect = UserRequestError(code, message, "internal detail")
    response = client.delete(DETAIL, headers=bearer(USER_ACCESS))
    assert (response.status_code, response.json()) == (200, {"code": code, "message": message, "data": None})


def test_playlist_detail_head_options_and_path_shape(setup):
    client, store = setup
    store.by_id.return_value = {**PLAYLIST, "visibility": "PRIVATE", "videoList": [{"videoId": "video-example"}]}
    headers = bearer(APP_ACCESS)
    response = client.get(DETAIL, headers=headers)
    assert response.json()["data"] == store.by_id.return_value
    head = client.head(DETAIL, headers=headers)
    assert (head.status_code, head.content) == (200, b"")
    options = client.options(DETAIL, headers=headers)
    assert set(options.headers["Allow"].split(",")) == {"GET", "HEAD", "PATCH", "DELETE", "OPTIONS"}
    assert client.get(DETAIL + "/items/unexpected/extra", headers=headers).status_code == 404


@pytest.mark.parametrize(("content", "content_type"), [
    (b"[]", "application/json"), (b'{"title":[]}', "application/json"), (b"{}", "text/plain"),
])
def test_playlist_rejects_invalid_dto(setup, content, content_type):
    client, store = setup
    response = client.post(PATH, headers={**bearer(USER_ACCESS), "Content-Type": content_type}, content=content)
    assert response.json() == {"code": 1, "message": "未知错误", "data": None}
    assert store.mock_calls == []


@pytest.fixture
def mongo_store():
    db = Mock()
    db.client.start_session.return_value = MagicMock()
    session = db.client.start_session.return_value.__enter__.return_value
    session.with_transaction.side_effect = lambda change: change(session)
    db.playlist.find_one.return_value = {
        "_id": "playlist-example", "ownerId": USER, "visibility": "PRIVATE",
        "createTime": NOW, "updateTime": NOW, "deleted": False,
        "videoList": [{"playItemId": "item-example", "videoId": "video-example"}],
    }
    db.playlist.find_one_and_update.return_value = db.playlist.find_one.return_value
    return MongoPlaylists(lambda: db, UTC), db


def test_playlist_patch_preserves_visibility_inside_transaction(mongo_store):
    store, db = mongo_store
    data = store.mutate(action="updatePlaylist", owner=USER,
                        request={"playlistId": "playlist-example", "title": "new", "description": None})
    assert data["visibility"] == "PRIVATE"
    update = db.playlist.find_one_and_update.call_args.args[1]
    assert "visibility" not in update["$set"]
    assert update["$unset"] == {"description": ""}


def test_duplicate_v1_add_is_rejected_without_changing_legacy_retry_behavior(mongo_store):
    store, db = mongo_store
    args = dict(action="addPlaylistItem", owner=USER,
                request={"playlistId": "playlist-example", "videoIdList": ["video-example"],
                         "addMode": "ADD_TO_BOTTOM"})
    with pytest.raises(UserRequestError) as error:
        store.mutate(**args, reject_duplicates=True)
    assert error.value.code == 1
    assert store.mutate(**args)["videoList"] == [{"playItemId": "item-example", "videoId": "video-example"}]
    db.playItem.insert_one.assert_not_called()


def test_mapped_add_and_remove_reuse_ordered_refs_and_soft_delete(mongo_store):
    store, db = mongo_store
    store.mutate(action="addPlaylistItem", owner=USER,
                 request={"playlistId": "playlist-example", "videoIdList": ["second"],
                          "addMode": "ADD_TO_BOTTOM"}, reject_duplicates=True)
    inserted = db.playItem.insert_one.call_args.args[0]
    assert inserted["videoId"] == "second"
    update = db.playlist.find_one_and_update.call_args.args[1]
    assert update["$push"] == {"videoList": {"$each": [{"playItemId": str(inserted["_id"]), "videoId": "second"}]}}

    db.playItem.find.return_value = [{"_id": "item-example", "videoId": "video-example"}]
    store.mutate(action="deletePlaylistItem", owner=USER,
                 request={"playlistId": "playlist-example", "videoIdList": ["video-example"],
                          "deleteMode": "VIDEO_ID_LIST"})
    query, update = db.playItem.update_many.call_args.args
    assert query == {"_id": {"$in": ["item-example"]}}
    assert update["$set"]["isDelete"] is True
    assert db.playlist.find_one_and_update.call_args.args[1] == {
        "$pull": {"videoList": {"playItemId": {"$in": ["item-example"]}}}}
