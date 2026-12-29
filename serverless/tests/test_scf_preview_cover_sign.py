import json
from unittest.mock import MagicMock

import pytest
from test_preview_projection import PROJECTIONS

from video_serverless import backend_runtime, backend_scf

BASE_ENV = {
    "BACKEND_READ_ONLY_PREVIEW": "true",
    "V2_PREVIEW_MONGODB_URI": "mongodb://readonly.invalid",
    "V2_PREVIEW_MONGODB_DATABASE": "video-2022",
    "V2_PREVIEW_COVER_BASE_URL": "https://covers.invalid",
}
OSS_ENV = {
    "V2_PREVIEW_COVER_OSS_SIGNING": "true",
    "OSS_BUCKET": "video-2022-dev",
    "OSS_ENDPOINT": "oss-cn-beijing.aliyuncs.com",
    "OSS_ACCESS_KEY_ID": "fake-ak",
    "OSS_ACCESS_KEY_SECRET": "fake-sk",
}
LIST_EVENT = {
    "httpMethod": "GET",
    "path": "/video/getPublicVideoList",
    "queryString": {"skip": "0", "limit": "1"},
    "headers": {"Host": "serverless.oneclick.video"},
}


@pytest.fixture
def public_db(monkeypatch):
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    db = MagicMock()
    video, cover, user = MagicMock(), MagicMock(), MagicMock()
    cursor = video.find.return_value.sort.return_value.skip.return_value.limit.return_value
    cursor.__iter__.return_value = [{"_id": "v1", "coverId": "c1", "visibility": "PUBLIC"}]
    video.count_documents.return_value = 1
    cover.find.return_value = [{"_id": "c1", "key": "covers/2026/a b.jpg"}]
    user.find_one.return_value = None
    db.get_collection.side_effect = lambda name, **kw: {"video": video, "cover": cover, "user": user}[name]
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    return video, cover


def test_default_plain_origin_keeps_unsigned_urls(public_db, monkeypatch):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    for key, value in BASE_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("V2_PREVIEW_COVER_OSS_SIGNING", raising=False)
    reply = backend_scf.main_handler(LIST_EVENT, None)
    assert reply["statusCode"] == 200
    row = json.loads(reply["body"])["data"]["list"][0]
    assert row["coverUrl"] == "https://covers.invalid/covers/2026/a%20b.jpg"


def test_oss_signing_mode_signs_real_oss_urls_over_https(public_db, monkeypatch):
    for key, value in {**BASE_ENV, **OSS_ENV}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("V2_PREVIEW_COVER_BASE_URL")
    video, cover = public_db
    reply = backend_scf.main_handler(LIST_EVENT, None)
    assert reply["statusCode"] == 200
    data = json.loads(reply["body"])["data"]
    assert data["total"] == 1
    cover_url = data["list"][0]["coverUrl"]
    assert cover_url.startswith("https://video-2022-dev.s3.oss-cn-beijing.aliyuncs.com/covers/2026/a%20b.jpg?")
    assert "X-Amz-Credential=fake-ak%2F" in cover_url and "X-Amz-Signature=" in cover_url
    video.find.assert_called_once_with({"visibility": "PUBLIC"}, projection=PROJECTIONS["video"])
    cover.find.assert_called_once_with({"_id": {"$in": ["c1"]}}, projection=PROJECTIONS["cover"])


@pytest.mark.parametrize("value", ["", "yes", "1", "TRUEISH"])
def test_invalid_signing_flag_fails_before_mongo(monkeypatch, value):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    with pytest.raises(ValueError, match="V2_PREVIEW_COVER_OSS_SIGNING"):
        backend_runtime._preview_runtime({**BASE_ENV, **OSS_ENV, "V2_PREVIEW_COVER_OSS_SIGNING": value})
    probe.assert_not_called()


@pytest.mark.parametrize("missing", ["OSS_BUCKET", "OSS_ENDPOINT", "OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET"])
def test_missing_oss_key_fails_before_mongo(monkeypatch, missing):
    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    env = {**BASE_ENV, **OSS_ENV}
    env[missing] = "  "
    with pytest.raises(ValueError, match=missing):
        backend_runtime._preview_runtime(env)
    probe.assert_not_called()


def test_oss_signing_does_not_require_plain_cover_origin():
    env = {k: v for k, v in {**BASE_ENV, **OSS_ENV}.items() if k != "V2_PREVIEW_COVER_BASE_URL"}
    urls = backend_runtime._preview_cover_urls(env)
    assert isinstance(urls, backend_runtime.SignedUrls)


@pytest.mark.parametrize("origin", ["http://covers.invalid", "https://oneclick.video", "https://covers.invalid/path"])
def test_plain_cover_origin_still_validated_without_signing(origin):
    with pytest.raises(ValueError, match="Invalid preview cover origin"):
        backend_runtime._preview_cover_urls({**BASE_ENV, "V2_PREVIEW_COVER_BASE_URL": origin})


def test_preview_display_timezone_follows_backend_timezone(public_db, monkeypatch):
    from datetime import UTC, datetime

    video, _ = public_db
    cursor = video.find.return_value.sort.return_value.skip.return_value.limit.return_value
    cursor.__iter__.return_value = [{
        "_id": "v1", "coverId": "c1", "visibility": "PUBLIC",
        "createTime": datetime(2026, 9, 16, 1, 42, 39, 660000, tzinfo=UTC),
    }]
    for key, value in {**BASE_ENV, **OSS_ENV}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("BACKEND_TIMEZONE", raising=False)
    reply = backend_scf.main_handler(LIST_EVENT, None)
    assert json.loads(reply["body"])["data"]["list"][0]["createTimeString"] == "2026-09-16 09:42:39"

    monkeypatch.setenv("BACKEND_TIMEZONE", "UTC")
    backend_runtime._runtime = None
    reply = backend_scf.main_handler(LIST_EVENT, None)
    row = json.loads(reply["body"])["data"]["list"][0]
    assert row["createTimeString"] == "2026-09-16 01:42:39"
    assert row["createTime"] == "2026-09-16T01:42:39.660Z"
