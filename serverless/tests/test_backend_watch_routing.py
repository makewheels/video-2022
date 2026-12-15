"""Opt-in root application must preserve signed playback and the existing route set."""

from datetime import UTC, datetime
from time import time_ns
from unittest.mock import Mock, call
from urllib.parse import parse_qs, urlsplit

import pytest
from bson import ObjectId
from starlette.testclient import TestClient
from test_playlist_http import CHILD, MASTER, task
from test_user_mongo_reads import golden_document
from test_user_mongo_reads import isolated_database as isolated_database
from test_watch_info import Urls

from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
from video_serverless.adapters.mongo_file_redirects import MongoFileRedirectKeys
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.file_access import FileRedirects


def build(provider, **options):
    return build_backend_application(provider, Urls(), profile="prod", local_clock=datetime.now,
                                     display_timezone=UTC, worker=1, datacenter=1, **options)


@pytest.mark.parametrize("options", [
    {"playback_signature_secret": "fixture-secret"},
    {"internal_base_url": "https://example.invalid"},
    {"playback_signature_secret": "", "internal_base_url": "https://example.invalid"},
    {"playback_signature_secret": "fixture-secret", "internal_base_url": ""},
])
def test_incomplete_configuration_fails_before_database_access(options):
    def forbidden():
        pytest.fail("Invalid configuration must fail before database access")
    with pytest.raises(ValueError, match="Playback"):
        build(forbidden, **options)


def test_default_factory_keeps_playback_uninstalled():
    app = build(lambda: pytest.fail("Unused routes must not access Mongo"))
    with TestClient(create_user_asgi(app)) as client:
        for path in ("/watchController/getWatchInfo", "/watchController/getMultivariantPlaylist.m3u8",
                     "/watchController/getM3u8Content.m3u8"):
            assert client.get(path).status_code == 404


@pytest.mark.parametrize("provider,status", [
    ("ALIYUN_MPS_TRANSCODE", "TranscodeSuccess"),
    ("ALIYUN_CLOUD_FUNCTION_TRANSCODE", "FINISHED"),
])
def test_legacy_480p_ts_playlist_and_segments_use_stored_objects(provider, status):
    video_id, task_id, first_id, second_id = (ObjectId() for _ in range(4))
    playlist_tags = ["#EXTM3U\r", "#EXT-X-VERSION:3\r", "#EXT-X-TARGETDURATION:6\r",
                     "#EXTINF:5.338667,\r", "#EXTINF:2.002,\r", "#EXT-X-ENDLIST"]
    first, second = [
        {"_id": file_id, "videoId": str(video_id), "transcodeId": str(task_id), "tsIndex": index,
         "fileType": "TRANSCODE_TS", "filename": f"legacy-{index:05}.ts", "key": f"archive/480p/{index:05}.ts"}
        for index, file_id in enumerate((first_id, second_id))
    ]
    content = "\n".join([*playlist_tags[:4], first["filename"] + "\r", playlist_tags[4],
                         second["filename"] + "\r", playlist_tags[5], "", ""])
    video, tasks, segments, progress, journal = (Mock() for _ in range(5))
    video.find_one.return_value = {"_id": video_id, "watch": {"watchId": "fixture-watch"}, "status": "READY",
                                   "visibility": "PUBLIC", "transcodeIds": [str(task_id)]}
    task_document = {"_id": task_id, "videoId": str(video_id), "provider": provider, "status": status,
                     "resolution": "480p", "width": 854, "height": 480,
                     "maxBitrate": 900000, "averageBitrate": 700000,
                     "tsFileIds": [str(first_id), str(second_id)], "m3u8Content": content}
    tasks.find.return_value = [task_document]
    tasks.find_one.return_value = task_document
    segments.find.return_value = [second, first]
    stored_keys = {file["_id"]: {"key": file["key"]} for file in (first, second)}
    segments.find_one.side_effect = lambda query, projection: stored_keys.get(query["_id"])
    progress.find_one.return_value = None
    collections = {"video": video, "transcode": tasks, "tsFile": segments, "progress": progress, "requestLog": journal}
    database = Mock()
    database.get_collection.side_effect = collections.__getitem__

    def database_provider():
        return database

    signer = Mock()
    signer.sign.side_effect = lambda key, seconds: "https://storage.invalid/" + key + "?Signature=synthetic"
    secret = "fixture-secret"
    redirects = FileRedirects(keys=MongoFileRedirectKeys(database_provider=database_provider), urls=signer,
                              signatures=HmacAccessSignatures(secret=secret, clock_ms=lambda: time_ns() // 1_000_000))
    app = build(database_provider, playback_signature_secret=secret, internal_base_url="https://example.invalid",
                file_redirects=redirects)
    with TestClient(create_user_asgi(app), base_url="https://example.invalid", follow_redirects=False) as client:
        info = client.get("/watchController/getWatchInfo", params={"watchId": "fixture-watch", "clientId": "c",
                                                                 "sessionId": "s"})
        assert info.status_code == 200 and info.json()["code"] == 0
        master = client.get(info.json()["data"]["multivariantPlaylistUrl"])
        assert master.status_code == 200
        header, stream, child_url = master.text.splitlines()
        assert header == "#EXTM3U"
        assert stream == "#EXT-X-STREAM-INF:BANDWIDTH=900000,AVERAGE-BANDWIDTH=700000,RESOLUTION=854x480"
        assert urlsplit(child_url).path == "/watchController/getM3u8Content.m3u8"
        assert parse_qs(urlsplit(child_url).query)["transcodeId"] == [str(task_id)]

        mime = "application/vnd.apple.mpegurl"
        child = client.get(child_url, headers={"Accept": mime})
        assert child.status_code == 200 and child.headers["Content-Type"] == mime + ";charset=UTF-8"
        lines = child.text.split("\n")
        assert lines[:4] + lines[5:6] + lines[7:] == playlist_tags
        signer.sign.assert_not_called()
        for url, file in zip((lines[4], lines[6]), (first, second), strict=True):
            segment = urlsplit(url)
            assert segment.netloc == "example.invalid" and segment.path == "/file/access"
            query = parse_qs(segment.query)
            expected = {"resolution": "480p", "tsIndex": str(file["tsIndex"]), "fileType": "TRANSCODE_TS",
                        "videoId": str(video_id), "clientId": "c", "sessionId": "s", "fileId": str(file["_id"])}
            assert {key: query[key] for key in expected} == {key: [value] for key, value in expected.items()}
            response = client.get(url)
            assert response.status_code == 302
            assert response.headers["Location"] == f"https://storage.invalid/{file['key']}?Signature=synthetic"
            assert response.headers["Content-Type"] == "application/json"
            assert response.json() == {"code": 0, "data": None, "message": "success"}

    assert tasks.mock_calls == [call.find({"_id": {"$in": [task_id]}}), call.find_one({"_id": task_id})]
    assert segments.mock_calls == [call.find({"_id": {"$in": [first_id, second_id]}}),
                                   call.find_one({"_id": first_id}, {"key": 1}),
                                   call.find_one({"_id": second_id}, {"key": 1})]
    assert signer.mock_calls == [call.sign(first["key"], 10800), call.sign(second["key"], 10800)]
    assert [entry.args[0]["requestPath"] for entry in journal.insert_one.call_args_list] == [
        "/watchController/getWatchInfo", "/watchController/getMultivariantPlaylist.m3u8",
        "/watchController/getM3u8Content.m3u8",
    ]
    assert {entry.args[0] for entry in database.get_collection.call_args_list} == collections.keys()


def test_root_factory_private_playback_chain_and_user_routes_share_one_cycle(isolated_database):
    database = isolated_database
    user = golden_document()
    database.user.insert_one(user)
    database.video.insert_one({"_id": "fixture-video", "watch": {"watchId": "fixture-watch"},
                               "visibility": "PRIVATE", "uploaderId": user["_id"]})
    task(database)
    before = database.video.find_one()
    before_user = database.user.find_one()
    app = build(lambda: database, playback_signature_secret="fixture-secret",
                internal_base_url="https://example.invalid")
    assert app.watch.cycle is app.users.cycle
    assert app.watch.playlists.cycle is app.users.cycle
    with TestClient(create_user_asgi(app)) as client:
        info = client.get("/watchController/getWatchInfo", params={"watchId": "fixture-watch"},
                          headers={"token": user["token"]})
        assert info.json()["code"] == 0
        master = client.get(info.json()["data"]["multivariantPlaylistUrl"])
        assert master.status_code == 200 and "#EXT-X-STREAM-INF" in master.text
        child = client.get(master.text.splitlines()[-1])
        assert child.status_code == 200 and child.text.startswith("#EXTM3U\r\nhttps://example.invalid/file/access?")
        query = parse_qs(urlsplit(child.text.splitlines()[-1]).query)
        assert query["videoId"] == ["fixture-video"] and "sign" in query
        assert database.requestLog.count_documents({}) == 3
        denied = client.get("/watchController/getMultivariantPlaylist.m3u8", params={"videoId": "fixture-video"})
        assert denied.json()["code"] == 35
        profile = client.get("/user/getUserByToken", params={"token": user["token"]})
        assert profile.json()["code"] == 0
    assert database.requestLog.count_documents({}) == 5
    assert database.exceptionLog.count_documents({}) == 1
    assert database.video.find_one() == before
    assert database.user.find_one() == before_user
    assert database.get_collection("client").count_documents({}) == 0


def test_private_playback_rejects_cross_video_grants_tasks_and_files():
    base_url = "https://example.invalid"
    secret = "fixture-secret"
    owner_token = "fixture-source-owner"
    source, target = "fixture-private-source", "fixture-private-target"
    videos, tasks, files = {}, {}, {}
    for video_id in (source, target):
        task_id, file_id = f"task-{video_id}", f"file-{video_id}"
        videos[video_id] = {"_id": video_id, "watch": {"watchId": f"watch-{video_id}"},
                            "uploaderId": f"owner-{video_id}", "visibility": "PRIVATE", "status": "READY",
                            "transcodeIds": [task_id]}
        tasks[task_id] = {"_id": task_id, "videoId": video_id, "resolution": "720p",
                          "provider": "LOCAL_TRANSCODE", "status": "FINISHED", "tsFileIds": [file_id],
                          "m3u8Content": "#EXTM3U\nsegment.ts\n"}
        files[file_id] = {"_id": file_id, "videoId": video_id, "transcodeId": task_id,
                          "filename": "segment.ts", "tsIndex": 0, "key": f"{video_id}/segment.ts"}

    collections = {name: Mock() for name in ("video", "user", "progress", "transcode", "tsFile",
                                             "requestLog", "exceptionLog")}
    videos_by_watch_id = {doc["watch"]["watchId"]: doc for doc in videos.values()}
    collections["video"].find_one.side_effect = lambda query, *args: (
        videos.get(query["_id"]) if "_id" in query else videos_by_watch_id.get(query["watch.watchId"])
    )
    collections["user"].find_one.side_effect = lambda query, **options: (
        {"_id": f"owner-{source}"} if query == {"token": owner_token} else None
    )
    collections["progress"].find_one.return_value = None
    collections["transcode"].find_one.side_effect = lambda query: tasks.get(query["_id"])
    collections["transcode"].find.side_effect = lambda query: [tasks[key] for key in query["_id"]["$in"]]
    segments = collections["tsFile"]
    segments.find.side_effect = lambda query: [files[key] for key in query["_id"]["$in"]]
    segments.find_one.side_effect = lambda query, projection: files.get(query["_id"])
    database = Mock()
    database.get_collection.side_effect = lambda name, **options: collections[name]

    def database_provider():
        return database

    storage = Mock()
    storage.sign.return_value = "https://storage.invalid/source?signature=fixture"
    redirects = FileRedirects(keys=MongoFileRedirectKeys(database_provider=database_provider), urls=storage,
                              signatures=HmacAccessSignatures(secret=secret, clock_ms=lambda: time_ns() // 1_000_000))
    app = build(database_provider, playback_signature_secret=secret, internal_base_url=base_url,
                file_redirects=redirects, file_access_events=storage.events)

    with TestClient(create_user_asgi(app), base_url=base_url, follow_redirects=False) as client:
        info = client.get("/watchController/getWatchInfo", headers={"token": owner_token},
                          params={"watchId": f"watch-{source}", "clientId": "fixture-client",
                                  "sessionId": "fixture-session"})
        assert info.json()["code"] == 0
        master_url = info.json()["data"]["multivariantPlaylistUrl"]
        master = client.get(master_url)
        assert master.status_code == 200 and master.text.startswith("#EXTM3U\n")
        child_url = master.text.splitlines()[-1]
        child = client.get(child_url)
        assert child.status_code == 200 and child.text.startswith("#EXTM3U\n")
        file_url = child.text.splitlines()[-1]
        delivery = client.get(file_url)
        assert delivery.status_code == 302 and delivery.headers["Location"] == storage.sign.return_value
        storage.sign.assert_called_once_with(f"{source}/segment.ts", 10800)
        storage.events.record.assert_called_once()
        storage.reset_mock()
        segments.reset_mock()

        for url, path, changes in (
            (master_url, MASTER, {"videoId": target}),
            (child_url, CHILD, {"videoId": target, "transcodeId": f"task-{target}"}),
            (child_url, CHILD, {"transcodeId": f"task-{target}"}),
            (file_url, "/file/access", {"videoId": target}),
            (file_url, "/file/access", {"fileId": f"file-{target}"}),
        ):
            assert urlsplit(url).path == path
            query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
            rejected = client.get(path, params=query | changes)
            assert rejected.status_code == 200, (path, changes)
            assert rejected.json() == {"code": 35, "message": "文件访问签名无效", "data": None}, (path, changes)
            assert "Location" not in rejected.headers

    assert segments.mock_calls == []
    assert storage.mock_calls == []


def test_quality_switch_preserves_each_variant_timeline_and_segment_redirects():
    base_url = "https://example.invalid"
    context = {"videoId": "fixture-video", "clientId": "fixture-client", "sessionId": "fixture-session"}
    timeline = [
        "#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:5", "#EXT-X-MEDIA-SEQUENCE:17",
        '#EXT-X-MAP:URI="init.mp4"', "#EXTINF:4.500,", "first.m4s",
        "#EXTINF:4.250,", "second.m4s", "#EXTINF:2.000,", "third.m4s", "#EXT-X-ENDLIST",
    ]
    variants = {}
    files = {}
    for resolution, width, height, peak, average in (
        ("720p", 1280, 720, 1800000, 1500000), ("480p", 854, 480, 900000, 700000),
    ):
        task_id = f"task-{resolution}"
        variant_files = [
            {"_id": f"{resolution}-{filename}", "filename": filename, "videoId": context["videoId"],
             "transcodeId": task_id, "tsIndex": index, "fileType": "TRANSCODE_TS", "key": f"{resolution}/{filename}"}
            for index, filename in enumerate(("init.mp4", "first.m4s", "second.m4s", "third.m4s"), start=-1)
        ]
        files[task_id] = variant_files
        variants[task_id] = {
            "_id": task_id, "videoId": context["videoId"], "resolution": resolution,
            "provider": "LOCAL_TRANSCODE", "status": "FINISHED",
            "width": width, "height": height, "maxBitrate": peak, "averageBitrate": average,
            "actualCodecs": "avc1.64001f,mp4a.40.2",
            "tsFileIds": [file["_id"] for file in variant_files], "m3u8Content": "\n".join(timeline) + "\n",
        }
    low, high = "task-480p", "task-720p"
    video, tasks, segments, journal = (Mock() for _ in range(4))
    video.find_one.return_value = {"_id": context["videoId"], "visibility": "PUBLIC", "transcodeIds": [low, high]}
    tasks.find.return_value = list(variants.values())
    tasks.find_one.side_effect = lambda query: variants[query["_id"]]
    by_id = {file["_id"]: file for variant_files in files.values() for file in variant_files}
    segments.find.side_effect = lambda query: [
        by_id[file_id] for file_id in reversed(query["_id"]["$in"])
    ]
    segments.find_one.side_effect = lambda query, projection: {"key": by_id[query["_id"]]["key"]}
    database = Mock()
    database.get_collection.side_effect = {
        "video": video, "transcode": tasks, "tsFile": segments, "requestLog": journal,
    }.__getitem__

    def database_provider():
        return database

    signer = Mock()
    signer.sign.side_effect = lambda key, seconds: f"https://storage.invalid/{key}"
    secret = "fixture-secret"
    redirects = FileRedirects(
        keys=MongoFileRedirectKeys(database_provider=database_provider), urls=signer,
        signatures=HmacAccessSignatures(secret=secret, clock_ms=lambda: time_ns() // 1_000_000),
    )
    app = build(database_provider, playback_signature_secret=secret, internal_base_url=base_url,
                file_redirects=redirects)
    mime = "application/vnd.apple.mpegurl"
    with TestClient(create_user_asgi(app), base_url=base_url, follow_redirects=False) as client:
        master = client.get("/watchController/getMultivariantPlaylist.m3u8", params=context, headers={"Accept": mime})
        assert master.status_code == 200
        assert master.headers["Content-Type"] == mime + ";charset=UTF-8"
        header, high_stream, high_url, low_stream, low_url = master.text.splitlines()
        assert header == "#EXTM3U"
        assert high_stream == ('#EXT-X-STREAM-INF:BANDWIDTH=1800000,AVERAGE-BANDWIDTH=1500000,'
                               'RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2"')
        assert low_stream == ('#EXT-X-STREAM-INF:BANDWIDTH=900000,AVERAGE-BANDWIDTH=700000,'
                              'RESOLUTION=854x480,CODECS="avc1.64001f,mp4a.40.2"')

        for task_id, child_url, media_index in ((low, low_url, 0), (high, high_url, 1), (low, low_url, 2)):
            variant = variants[task_id]
            resolution = variant["resolution"]
            child_path = urlsplit(child_url)
            assert child_path.path == "/watchController/getM3u8Content.m3u8"
            child_query = parse_qs(child_path.query)
            for name, value in {**context, "resolution": resolution, "transcodeId": task_id}.items():
                assert child_query[name] == [value]
            child = client.get(child_url, headers={"Accept": mime})
            assert child.status_code == 200
            assert child.headers["Content-Type"] == mime + ";charset=UTF-8"
            lines = child.text.splitlines()
            map_line = lines[4]
            assert map_line.startswith('#EXT-X-MAP:URI="') and map_line.endswith('"')
            init_url = map_line.removeprefix('#EXT-X-MAP:URI="').removesuffix('"')
            assert all(lines[index] == timeline[index] for index in (0, 1, 2, 3, 5, 7, 9, 11))
            assert len(lines) == len(timeline)
            media_urls = [lines[index] for index in (6, 8, 10)]
            for url, file in zip([init_url, *media_urls], files[task_id], strict=True):
                segment = urlsplit(url)
                assert segment.netloc == "example.invalid" and segment.path == "/file/access"
                query = parse_qs(segment.query)
                expected = {**context, "resolution": resolution, "tsIndex": str(file["tsIndex"]),
                            "fileType": file["fileType"], "fileId": file["_id"]}
                assert {name: query[name] for name in expected} == {name: [value] for name, value in expected.items()}

            init_file, *media_files = files[task_id]
            for url, file in ((init_url, init_file), (media_urls[media_index], media_files[media_index])):
                response = client.get(url)
                assert response.status_code == 302
                assert response.headers["Location"] == f"https://storage.invalid/{file['key']}"

    assert signer.mock_calls == [
        call.sign("480p/init.mp4", 10800), call.sign("480p/first.m4s", 10800),
        call.sign("720p/init.mp4", 10800), call.sign("720p/second.m4s", 10800),
        call.sign("480p/init.mp4", 10800), call.sign("480p/third.m4s", 10800),
    ]
