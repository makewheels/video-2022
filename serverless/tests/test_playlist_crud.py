import json
import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory
from threading import Barrier

import pytest
from bson import ObjectId
from pymongo import MongoClient

from video_serverless.adapters.mongo_playlists import MongoPlaylists, key
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.playlist_positions import removal, swap_positions
from video_serverless.ports.request_identity import RequestMetadata


@pytest.fixture(scope="module")
def mongo():
    executable = shutil.which("mongod")
    if not executable:
        pytest.skip("Local mongod required for transaction tests")
    with TemporaryDirectory(prefix="playlist-mongo-") as directory, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        process = subprocess.Popen([executable, "--dbpath", directory, "--port", str(port),
                                    "--bind_ip", "127.0.0.1", "--replSet", "playlist-test"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with MongoClient("127.0.0.1", port, directConnection=True, serverSelectionTimeoutMS=15000) as client:
                client.admin.command("replSetInitiate", {"_id": "playlist-test", "members": [
                    {"_id": 0, "host": f"127.0.0.1:{port}"}]})
            with MongoClient("127.0.0.1", port, replicaSet="playlist-test", serverSelectionTimeoutMS=15000) as client:
                yield client.playlist_test
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture
def store(mongo):
    for name in ("user", "playlist", "playItem", "video"):
        mongo[name].delete_many({})
    mongo.user.insert_many([{"_id": name, "token": name} for name in ("owner", "other")])
    now = datetime.now(UTC)
    mongo.video.insert_many([{"_id": v, "title": v, "createTime": now, "updateTime": now} for v in "abcde"])
    return MongoPlaylists(lambda: mongo, UTC)


def add(store, pid, videos, mode="ADD_TO_BOTTOM"):
    return store.mutate("addPlaylistItem", "owner", {"playlistId": pid, "videoIdList": list(videos), "addMode": mode})


def test_concurrent_add_move_and_soft_removal(store, mongo):
    pid = store.create("owner", {"title": "顺序"})["id"]
    add(store, pid, "ab")
    add(store, pid, "cd", "ADD_TO_TOP")
    mongo.playlist.update_one({"_id": ObjectId(pid)}, {"$set": {"legacy": 123}})
    barrier = Barrier(3)

    def write(action):
        barrier.wait()
        if action == "move":
            store.mutate("movePlaylistItem", "owner", {"playlistId": pid, "videoId": "b", "moveMode": "TO_TOP"})
        else:
            add(store, pid, "ee")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(write, ["add", "move", "add"]))
    doc = store.get(pid)
    assert doc["legacy"] == 123 and [r["videoId"] for r in doc["videoList"]] == list("bcade")
    assert mongo.playItem.count_documents({}) == 5
    eid = doc["videoList"][-1]["playItemId"]
    store.mutate("deletePlaylistItem", "owner", {"playlistId": pid, "deleteMode": "SINGLE_INDEX", "singleIndex": 4})
    assert mongo.playItem.find_one({"_id": key(eid)})["isDelete"] is True
    assert len(store.get(pid)["videoList"]) == 4
    assert store.related("owner", "e") == [pid]  # Java reverse query includes soft-deleted items.


@pytest.mark.parametrize("mode,fields,expected", [
    ("VIDEO_ID_LIST", {"videoIdList": ["a"]}, "a"), ("PLAY_ITEM_ID_LIST", {"playItemIdList": ["2"]}, "b"),
    ("SINGLE_INDEX", {"singleIndex": 1}, "b"), ("INDEX_LIST", {"indexList": [1, 0]}, "ba"),
    ("INDEX_RANGE", {"startIndex": 0, "endIndex": 1}, "a"), ("ALL_ITEMS", {}, "ab"),
    ("TIME_RANGE", {"startTime": 0, "endTime": 0}, "a"),
    ("UPDATE_TIME_RANGE", {"startTime": 0, "endTime": 0}, "b")])
def test_delete_modes(mode, fields, expected):
    epoch = datetime.fromtimestamp(0, UTC)
    later = epoch + timedelta(seconds=1)
    items = [{"_id": 1, "videoId": "a", "createTime": epoch, "updateTime": later},
             {"_id": 2, "videoId": "b", "createTime": later, "updateTime": epoch}]
    assert [i["videoId"] for i in removal(items, {"deleteMode": mode, **fields})] == list(expected)


@pytest.mark.parametrize("mode,fields,target", [
    ("TO_INDEX", {"toIndex": 1}, 1), ("TO_BOTTOM", {}, 2), ("TO_TOP", {}, 0),
    ("BEFORE_VIDEO", {"toVideoId": "b"}, 1), ("AFTER_VIDEO", {"toVideoId": "c"}, 2)])
def test_move_modes(mode, fields, target):
    refs = [{"videoId": v} for v in "abc"]
    assert swap_positions(refs, {"moveMode": mode, "videoId": "a", **fields}) == (0, target)


@pytest.fixture
def call(store, mongo):
    from video_serverless.playlist_crud_application import METHODS

    options = dict(profile="dev", local_clock=lambda: datetime.now(UTC), display_timezone=UTC, worker=0, datacenter=0)
    default = build_backend_application(lambda: mongo, None, **options)
    assert default.playlists is None and not (METHODS.keys() & default.routing.methods.keys())
    app = build_backend_application(lambda: mongo, None, playlist_crud=True, **options)

    def call(action, token="owner", **fields):
        path = "/playlist/" + action
        headers = (("token", token),) if token else ()
        req = RequestMetadata(METHODS[path], path, path, "127.0.0.1", headers, tuple(fields.items()))
        return json.loads(app.dispatch(req, json.dumps(fields).encode()).response.body)

    return call


def test_http_contract(call, mongo):
    assert call("createPlaylist", title="") == {"code": 1, "message": "播放列表title为空", "data": None}
    created = call("createPlaylist", title="  ", description="描述", visibility="PRIVATE")
    assert created["message"] == "playlist created"
    doc = created["data"]
    assert doc["visibility"] == "PUBLIC" and doc["ownerId"] == "owner" and doc["videoList"] is None
    pid = doc["id"]
    assert mongo.playlist.find_one({"_id": key(pid)})["_class"].endswith("list.bean.Playlist")
    assert call("updatePlaylist", token="other", title="x", playlistId=pid)["code"] == 53
    assert call("updatePlaylist", token="", title="x", playlistId=pid)["code"] == 14
    assert call("updatePlaylist", title="x", playlistId=pid, visibility="bad")["code"] == 1
    updated = call("updatePlaylist", title="改", playlistId=pid, visibility="PRIVATE")["data"]
    assert updated["visibility"] == "PRIVATE" and updated["description"] is None
    assert call("getMyPlaylistByPage", token="", skip="0", limit="1")["code"] == 401
    assert call("addPlaylistItem", token="", playlistId=pid)["code"] == 401
    assert call("addPlaylistItem", playlistId=pid, videoIdList=["missing"], addMode="ADD_TO_TOP")["code"] == 22
    added = call("addPlaylistItem", playlistId=pid, videoIdList=["a", "b"], addMode="ADD_TO_TOP")["data"]
    assert [r["videoId"] for r in added["videoList"]] == ["b", "a"]
    assert call("getPlaylistById", playlistId=pid, token="")["data"]["videoList"] is None
    assert call("getPlaylistById", playlistId=pid, showVideoList="true")["data"] == added
    assert [r["title"] for r in call("getPlayItemListDetail", playlistId=pid)["data"]] == ["b", "a"]
    assert call("getPlaylistByVideoId", videoId="a")["data"] == [pid]
    for action, extra in [
        ("movePlaylistItem", {"videoId": "a", "moveMode": "TO_TOP"}),
        ("deletePlaylistItem", {"videoIdList": ["a"], "deleteMode": "VIDEO_ID_LIST"}),
    ]:
        assert call(action, token="other", playlistId=pid, **extra)["code"] == 53
        assert call(action, playlistId=pid, **extra) == {
            "code": 0, "data": None, "message": {
                "movePlaylistItem": "video position moved",
                "deletePlaylistItem": "video removed from playlist",
            }[action]}
    assert call("getPlaylistByVideoId", token="other", videoId="a")["data"] == []
    assert call("addPlaylistItem", playlistId=pid, videoIdList="abc", addMode="ADD_TO_TOP")["code"] == 1
    assert call("addPlaylistItem", playlistId=pid, videoIdList=["c", "missing"], addMode="ADD_TO_TOP")["code"] == 22
    assert mongo.playItem.count_documents({"videoId": "c"}) == 0
    assert call("movePlaylistItem", playlistId=pid, videoId="b", moveMode="TO_INDEX", toIndex=-1)["code"] == 1
    second = call("createPlaylist", title="second")["data"]["id"]
    third = call("createPlaylist", title="third")["data"]["id"]
    for i, playlist_id in enumerate([pid, second, third]):
        mongo.playlist.update_one({"_id": key(playlist_id)}, {"$set": {"updateTime": datetime(2020+i, 1, 1)}})
    for action in ("getMyPlaylistByPage", "getPlaylistByPage"):
        page = call(action, userId="owner", skip="0", limit="2")
        assert [p["id"] for p in page["data"]] == [second, pid]
    assert call("getPlaylistById", playlistId="missing")["code"] == 51
    before = mongo.playlist.find_one({"_id": key(pid)})
    items = list(mongo.playItem.find({"playlistId": pid}))
    assert call("deletePlaylist", playlistId=pid) == {"code": 0, "data": None, "message": "playlist deleted"}
    assert mongo.playlist.find_one({"_id": key(pid)}) == {**before, "deleted": True}
    assert list(mongo.playItem.find({"playlistId": pid})) == items
    for action in ("getPlaylistById", "getPlayItemListDetail", "deletePlaylist"):
        assert call(action, playlistId=pid)["code"] == 52
    for action in ("getMyPlaylistByPage", "getPlaylistByPage"):
        page = call(action, userId="owner", skip="0", limit="0")
        assert [r["id"] for r in page["data"]] == [third, second]
    for video in ("a", "b"):
        assert call("getPlaylistByVideoId", videoId=video)["data"] == [pid]
    assert call("recoverPlaylist", token="other", playlistId=pid)["code"] == 53
    assert call("recoverPlaylist", playlistId=pid) == {"code": 0, "data": None, "message": "playlist recovered"}
    assert mongo.playlist.find_one({"_id": key(pid)}) == before
    assert list(mongo.playItem.find({"playlistId": pid})) == items
    assert [r["videoId"] for r in call("getPlayItemListDetail", playlistId=pid)["data"]] == ["b"]
    assert [r["id"] for r in call("getMyPlaylistByPage", skip="0", limit="0")["data"]] == [third, second, pid]
    assert call("recoverPlaylist", playlistId=pid) == {"code": 1, "message": "未知错误", "data": None}


def test_state_permissions(call):
    pid = call("createPlaylist", title="权限")["data"]["id"]
    for action in ("deletePlaylist", "recoverPlaylist", "addPlaylistItem"):
        assert call(action, token="other", playlistId=pid)["code"] == 53
    assert call("deletePlaylist", token="", playlistId=pid)["code"] == 14
    assert call("deletePlaylist", token="", playlistId="missing")["code"] == 51
    assert call("recoverPlaylist", token="", playlistId="missing")["code"] == 14
    assert call("recoverPlaylist", playlistId="missing")["code"] == 51
    assert call("deletePlaylist", playlistId=pid)["code"] == 0
    assert call("recoverPlaylist", token="", playlistId=pid)["code"] == 14
    assert call("updatePlaylist", token="other", playlistId=pid, title="x")["code"] == 52


def test_concurrent_delete(call):
    pid = call("createPlaylist", title="并发删除")["data"]["id"]
    barrier = Barrier(2)

    def delete():
        barrier.wait(timeout=10)
        return call("deletePlaylist", playlistId=pid)["code"]

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(delete) for _ in range(2)]
        assert sorted(f.result() for f in results) == [0, 52]
    assert call("getPlaylistById", playlistId=pid)["code"] == 52
