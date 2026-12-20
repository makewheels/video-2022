"""Offline preview probes shared by both event formats."""

import importlib
import json
import os
from unittest.mock import MagicMock, patch


def preview_smoke(module, *, scf=False):
    config = {"V2_PREVIEW_MONGODB_URI": "mongodb://reader:fixture@localhost",
              "V2_PREVIEW_MONGODB_DATABASE": "fixture", "V2_PREVIEW_COVER_BASE_URL": "https://covers.invalid",
              "BACKEND_READ_ONLY_PREVIEW": "true", "BACKEND_HTTP_ONLY": "true"}
    if scf:
        config.pop("BACKEND_HTTP_ONLY")
    video = MagicMock(spec_set=["find", "count_documents"])
    cursor = video.find.return_value.sort.return_value
    item = {"_id": "item", "visibility": "PUBLIC", "coverId": "cover", "uploaderId": "user"}
    if scf:
        from datetime import UTC, datetime

        item["createTime"] = datetime(2026, 1, 1, tzinfo=UTC)
    cursor.skip.return_value.limit.return_value.__iter__.return_value = [item]
    video.count_documents.return_value = 1
    cover = MagicMock(spec_set=["find"])
    cover.find.return_value = [{"_id": "cover", "key": "a/b c.jpg"}]
    user = MagicMock(spec_set=["find_one"])
    user.find_one.return_value = None
    db = MagicMock(spec_set=["get_collection"])
    db.get_collection.side_effect = lambda name, **kw: {"video": video, "cover": cover, "user": user}[name]
    runtime = importlib.import_module("video_serverless.backend_runtime")
    with (patch.dict(os.environ, config, clear=True), patch.object(runtime, "_runtime", None),
          patch("pymongo.MongoClient") as client):
        client.return_value.__getitem__.return_value = db

        def get(path, method="GET", *, limit="1", **fields):
            if scf:
                event = {"httpMethod": method, "path": path, "headers": {"Host": "serverless.oneclick.video"},
                         "queryString": {"skip": "0", "limit": limit}, **fields}
                reply = module.main_handler(event, None)
                assert reply["isBase64Encoded"] is False
                return reply
            event = {"requestContext": {"http": {"method": "GET", "path": path}},
                     "rawQueryString": "skip=0&limit=1"}
            return module.handler(json.dumps(event).encode(), None)

        health = get("/healthCheck")
        assert health["statusCode"] == 200 and health["body"].startswith("ok ")
        alive = get("/healthz")
        assert alive["statusCode"] == 200 and json.loads(alive["body"]) == {"status": "ok"}
        if scf:
            assert get("/healthz", headers={"hOsT": None})["statusCode"] == 403
            assert get("/healthCheck", headers={"x-Forwarded-HOST": []})["statusCode"] == 403
            assert get("/video/getPublicVideoList", headers={"Host": ["oneclick.video"]})["statusCode"] == 403
            assert get("/healthz", body={})["statusCode"] == 403
            assert get("/video/getPublicVideoList", body="a", isBase64Encoded=True)["statusCode"] == 403
            assert get("/video/getPublicVideoList", limit="0")["statusCode"] == 403
            query = {"skip": "0", "limit": "1", "keyword": {"bad": True}}
            assert get("/video/getPublicVideoList", queryString=query)["statusCode"] == 403
            assert get("/video/getPublicVideoList", "POST")["statusCode"] == 403
            assert module.main_handler({"Records": []}, None)["statusCode"] == 403
        assert get("/heartbeat/add")["statusCode"] == 403
        client.assert_not_called()
        path = "/video/getPublicVideoList"
        if scf:
            def reject(settings, expected):
                with patch.dict(os.environ, settings, clear=True):
                    for health_path in ("/healthCheck", "/healthz"):
                        assert get(health_path)["statusCode"] == 200
                    client.assert_not_called()
                    try:
                        get(path)
                    except ValueError as error:
                        assert str(error) == expected
                    else:
                        raise AssertionError("Invalid SCF preview configuration accepted")
                    client.assert_not_called()

            settings = config | {"MONGODB_URI": "mongodb://legacy.invalid", "MONGODB_DATABASE": "legacy"}
            for key in ("V2_PREVIEW_MONGODB_URI", "V2_PREVIEW_MONGODB_DATABASE", "V2_PREVIEW_COVER_BASE_URL"):
                incomplete = settings.copy()
                del incomplete[key]
                reject(incomplete, f"Missing preview configuration: {key}")
            for uri in ("private.invalid", "https://private.invalid", "mongodb://reader:fixture@:27017",
                        "mongodb+srv:///db", "mongodb://private.invalid/?appName=a\nb"):
                reject(settings | {"V2_PREVIEW_MONGODB_URI": uri}, "Invalid preview MongoDB URI")
            for char in (" ", ".", "$", "/", "\\", '"'):
                reject(settings | {"V2_PREVIEW_MONGODB_DATABASE": f"private{char}fixture"},
                       "Invalid preview MongoDB database")
            for suffix in (" ", "\x01", "\x7f", "?", "#"):
                reject(settings | {"V2_PREVIEW_COVER_BASE_URL": f"https://covers.invalid{suffix}"},
                       "Invalid preview cover origin")
            for port in ("abc", "", "0", "65536"):
                reject(settings | {"V2_PREVIEW_COVER_BASE_URL": f"https://covers.invalid:{port}"},
                       "Invalid preview cover origin")
            os.environ.update(settings)
        reply = get(path)
        assert reply["statusCode"] == 200
        result = json.loads(reply["body"])
        assert result["code"] == 0 and result["data"]["total"] == 1
        row, = result["data"]["list"]
        assert row["id"] == "item" and row["coverUrl"] == "https://covers.invalid/a/b%20c.jpg"
        assert client.call_args.args == (config["V2_PREVIEW_MONGODB_URI"],)
        client.return_value.__getitem__.assert_called_once_with("fixture")
        projection = video.find.call_args.kwargs["projection"]
        video.find.assert_called_once_with({"visibility": "PUBLIC"}, projection=projection)
        assert projection["visibility"] == projection["watch.watchCount"] == 1
        assert "watch" not in projection and "secret" not in projection
        cursor.skip.assert_called_once_with(0)
        cursor.skip.return_value.limit.assert_called_once_with(1)
        video.count_documents.assert_called_once_with({"visibility": "PUBLIC"})
        user.find_one.assert_called_once()
        if scf:
            from pymongo.errors import OperationFailure

            marker = "fake-private-permission-detail"
            for read in (video.find, video.count_documents, cover.find, user.find_one):
                before = read.call_count
                read.side_effect = OperationFailure(marker, code=13)
                try:
                    denied = get(path)
                    assert read.call_count == before + 1
                    assert marker not in json.dumps(denied)
                    assert denied["statusCode"] == 200
                    assert json.loads(denied["body"]) == {"code": 1, "message": "未知错误", "data": None}
                    calls = len(client.mock_calls)
                    check = get("/healthCheck")
                    assert check["statusCode"] == 200 and check["body"].startswith("ok ")
                    live = get("/healthz")
                    assert live["statusCode"] == 200 and json.loads(live["body"]) == {"status": "ok"}
                    assert len(client.mock_calls) == calls
                finally:
                    read.side_effect = None
                recovered = get(path)
                assert recovered["statusCode"] == 200 and json.loads(recovered["body"]) == result
                assert read.call_count == before + 2
                client.assert_called_once()
                client.return_value.__getitem__.assert_called_once_with("fixture")
        video.find.side_effect = RuntimeError("offline")
        assert json.loads(get(path)["body"])["code"] == 1
