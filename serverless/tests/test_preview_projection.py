import json
from unittest.mock import MagicMock

import pytest

from video_serverless import backend_runtime

PROJECTIONS = {
    "video": {
        **dict.fromkeys((
            "_id", "uploaderId", "title", "description", "status", "visibility", "tags", "category",
            "createTime", "coverId", "videoType", "watch.watchCount", "watch.watchId", "watch.watchUrl",
            "watch.shortUrl", "mediaInfo.duration", "youTube.publishTime",
        ), 1),
        "_watchNull": {"$eq": [{"$type": "$watch"}, "null"]},
    },
    "cover": {"_id": 1, "key": 1},
    "user": {"_id": 1, "nickname": 1, "avatarUrl": 1, "phone": 1},
}


@pytest.mark.parametrize(("fields", "count"), [
    ({}, 0), ({"_watchNull": True}, None), ({"watch": {}}, 0),
    ({"watch": {"watchCount": None}}, None), ({"watch": {"watchCount": 7}}, 7),
])
def test_preview_projection(monkeypatch, fields, count):
    from index import main_handler

    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    monkeypatch.setenv("V2_PREVIEW_MONGODB_URI", "mongodb://fixture.invalid")
    monkeypatch.setenv("V2_PREVIEW_MONGODB_DATABASE", "fixture")
    monkeypatch.setenv("V2_PREVIEW_COVER_BASE_URL", "https://covers.invalid")
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    video, cover, user = MagicMock(), MagicMock(), MagicMock()
    db = MagicMock()
    db.get_collection.side_effect = lambda name, **kw: {"video": video, "cover": cover, "user": user}[name]
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    cursor = video.find.return_value.sort.return_value.skip.return_value.limit.return_value
    cursor.__iter__.return_value = [{
        "_id": "v", "visibility": "PUBLIC", "coverId": "c", "uploaderId": "u", "secret": "SENTINEL",
        "mediaInfo": {"duration": 32}, "videoType": "YOUTUBE", "youTube": {"publishTime": 0}, **fields,
    }]
    video.count_documents.return_value = 4
    cover.find.return_value = [{"_id": "c", "key": "a b", "secret": "SENTINEL"}]
    user.find_one.return_value = {"_id": "u", "phone": "13800138000", "avatarUrl": "avatar", "token": "SENTINEL"}
    reply = main_handler({"httpMethod": "GET", "path": "/video/getPublicVideoList",
                          "queryString": {"skip": "2", "limit": "1"}}, None)
    video.find.assert_called_once_with({"visibility": "PUBLIC"}, projection=PROJECTIONS["video"])
    video.find.return_value.sort.assert_called_once_with("createTime", -1)
    video.find.return_value.sort.return_value.skip.assert_called_once_with(2)
    video.find.return_value.sort.return_value.skip.return_value.limit.assert_called_once_with(1)
    video.count_documents.assert_called_once_with({"visibility": "PUBLIC"})
    cover.find.assert_called_once_with({"_id": {"$in": ["c"]}}, projection=PROJECTIONS["cover"])
    user.find_one.assert_called_once_with({"_id": "u"}, projection=PROJECTIONS["user"], max_time_ms=1000)
    assert "SENTINEL" not in reply["body"] and "13800138000" not in reply["body"]
    data = json.loads(reply["body"])["data"]
    assert data["total"] == 4
    (row,) = data["list"]
    assert (row["watchCount"], row["duration"], row["youtubePublishTimeString"]) == (count, 32, "1970-01-01 08:00:00")
    assert (row["uploaderName"], row["uploaderAvatarUrl"]) == ("138****8000", "avatar")
    assert row["coverUrl"] == "https://covers.invalid/a%20b"


def test_default_public_reads_keep_original_queries():
    from datetime import UTC

    from video_serverless.backend_bootstrap import build_public_videos

    db = MagicMock()
    video, cover, user = MagicMock(), MagicMock(), MagicMock()
    db.get_collection.side_effect = lambda name, **kw: {"video": video, "cover": cover, "user": user}[name]
    cursor = video.find.return_value.sort.return_value.skip.return_value.limit.return_value
    cursor.__iter__.return_value = [{"_id": "v", "uploaderId": "u", "coverId": "c", "_watchNull": True}]
    user.find_one.return_value = None
    page = build_public_videos(lambda: db, MagicMock(), UTC).page(0, 1, None)
    assert page.videos[0].source.watch_count == 0
    video.find.assert_called_once_with({"visibility": "PUBLIC"})
    cover.find.assert_called_once_with({"_id": {"$in": ["c"]}})
    user.find_one.assert_called_once_with({"_id": "u"}, max_time_ms=1000)
