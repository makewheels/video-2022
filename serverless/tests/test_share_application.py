from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from re import fullmatch
from unittest.mock import Mock

import pytest
from bson import Int64, ObjectId
from starlette.testclient import TestClient
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.share_links import ShareLinks
from video_serverless.request_cycle import RequestCycle
from video_serverless.share_application import ShareApplication


def backend(provider, enabled):
    return build_backend_application(provider, None, profile="prod", local_clock=lambda: datetime.now(),
                                     display_timezone=UTC, worker=1, datacenter=1, share_links=enabled)


def test_disabled_routes():
    with TestClient(create_user_asgi(backend(lambda: pytest.fail("unexpected database access"), False))) as client:
        for path in ("/share/create", "/share/stats", "/share/s/x", "/s/x"):
            assert client.get(path).status_code == 404


@pytest.mark.parametrize("record,location", [
    (None, None), ({"status": "DISABLED"}, None), ({"expiresAt": datetime(2000, 1, 1, tzinfo=UTC)}, None),
    ({"expiresAt": datetime(2030, 1, 1, tzinfo=UTC)}, "/watch/v1"),
    ({"playlistId": "p1", "watchId": "w1"}, "/watch/w1?list=p1"),
    ({"externalUrl": "https://example.org/a?b=c"}, "https://example.org/a?b=c"),
    ({"externalUrl": "https://example.org/\r\nInjected: x"}, None),
])
def test_redirect_outcomes(record, location):
    store = Mock()
    store.by_code.return_value = None if record is None else {"videoId": "v1", **record}
    app = ShareApplication(ShareLinks(store, Mock(), lambda: datetime(2026, 1, 1, tzinfo=UTC)),
                           RequestCycle(Mock(), Mock(), lambda: 0))
    with TestClient(create_user_asgi(app)) as client:
        for prefix in ("/s/", "/share/s/"):
            response = client.get(prefix + "legacy", follow_redirects=False)
            assert response.status_code == (302 if location else 404)
            assert response.headers.get("Location") == location
            assert response.content == b""


def test_create_identity_and_bson(isolated_database):
    db = isolated_database
    db.video.insert_one({"_id": "v1"})
    db.user.insert_one({"_id": "reader", "token": "valid"})
    app = backend(lambda: db, True)
    with TestClient(create_user_asgi(app)) as client:
        def create(token=None, video="v1"):
            response = client.get("/share/create", params={"videoId": video}, headers={"token": token} if token else {})
            assert response.status_code == 200
            return response.json()

        anon = create()["data"]
        assert anon["createdBy"] is None and create("invalid")["data"] == anon
        member = create("valid")["data"]
        assert member["createdBy"] == "reader" and member == create("valid")["data"]
        assert member["shortCode"] != anon["shortCode"] and fullmatch("[0-9a-f]{8}", member["shortCode"])
        assert create(video="missing") == {"code": 22, "message": "视频不存在", "data": None}
        assert member["lastReferrer"] is None and member["clickCount"] == 0
        row = db.shareLink.find_one({"_id": ObjectId(member["id"])})
        assert set(row) == {"_id", "createdBy", "createTime", "shortCode", "videoId", "clickCount"}
        assert isinstance(row["clickCount"], Int64)
        response = client.get("/share/s/" + member["shortCode"], follow_redirects=False)
        assert response.status_code == 302 and response.headers["Location"] == "/watch/v1"


def test_unique_code_collision_and_concurrent_pair(isolated_database):
    db = isolated_database
    db.video.insert_one({"_id": "race"})
    links = backend(lambda: db, True).shares.links
    codes = iter(["1234abcd", "1234abcd", "9876abcd"])
    deterministic = replace(links, short_code=lambda: next(codes))
    assert deterministic.create("race", "a")["shortCode"] == "1234abcd"
    assert deterministic.create("race", "b")["shortCode"] == "9876abcd"
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(lambda _: links.create("race", "c"), range(24)))
    assert len({row["_id"] for row in rows}) == 1
    assert db.shareLink.count_documents({"videoId": "race"}) == 3


def test_click_write_failure_still_redirects():
    store = Mock()
    store.by_code.return_value = {"videoId": "v1"}
    store.record_click.side_effect = RuntimeError("write failed")
    app = ShareApplication(ShareLinks(store, Mock(), Mock()), RequestCycle(Mock(), Mock(), lambda: 0))
    with TestClient(create_user_asgi(app)) as client:
        response = client.get("/s/legacy", headers={"Referer": "source"}, follow_redirects=False)
    assert response.status_code == 302 and response.headers["Location"] == "/watch/v1"
    store.record_click.assert_called_once_with("legacy", "source")


def test_concurrent_clicks_and_stats(isolated_database):
    db = isolated_database
    db.shareLink.insert_one({"shortCode": "legacy", "videoId": "concurrent-clicks", "clickCount": Int64(7)})
    app = backend(lambda: db, True)
    with TestClient(create_user_asgi(app)) as client:
        def click(i):
            return client.get("/s/legacy", headers={"Referer": str(i)}, follow_redirects=False).status_code

        def stats():
            return client.get("/share/stats", params={"shortCode": "legacy"}).json()["data"]

        with ThreadPoolExecutor(8) as pool:
            assert list(pool.map(click, range(24))) == [302] * 24
        row = stats()
        assert row["clickCount"] == 31 and row["lastReferrer"] in {str(i) for i in range(24)}
        assert client.get("/share/s/legacy", follow_redirects=False).status_code == 302
        assert stats() == {**row, "clickCount": 32, "lastReferrer": None}
        assert client.get("/share/stats?shortCode=missing").json() == {
            "code": 1, "message": "分享链接不存在", "data": None}
