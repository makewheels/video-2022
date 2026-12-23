"""Observe preview queries on an isolated standalone. This cannot verify account grants."""

import json
import os
from contextlib import ExitStack
from datetime import UTC, datetime

import pymongo
from pymongo.monitoring import CommandListener
from test_preview_projection import PROJECTIONS
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless import backend_runtime


class PreviewCommands(CommandListener):
    def __init__(self):
        self.events = []

    def started(self, event):
        self.events.append(event)

    def succeeded(self, event):
        pass

    def failed(self, event):
        pass


def assert_preview_reads(events, database):
    # PyMongo suppresses listener exceptions, so check every attempted command here.
    finds = set()
    for event in events:
        assert event.database_name == database
        name = event.command_name
        assert name in {"find", "aggregate"}
        collection = event.command[name]
        if name == "aggregate":
            assert collection == "video"
            pipeline = event.command["pipeline"]
            assert all(stage.keys() <= {"$match", "$group", "$count"} for stage in pipeline)
            assert pipeline[0] == {"$match": {"visibility": "PUBLIC"}}
        else:
            finds.add(collection)
            assert event.command["projection"] == PROJECTIONS[collection]
            if collection == "video":
                assert event.command["filter"] == {"visibility": "PUBLIC"}
    assert finds == {"video", "cover", "user"}


def test_scf_preview_mongo_scope(isolated_database, monkeypatch):
    from index import main_handler

    db = isolated_database
    db.video.insert_many([
        {"_id": "public", "visibility": "PUBLIC", "createTime": datetime(2025, 1, 1, tzinfo=UTC),
         "coverId": "poster", "uploaderId": "author", "watch": None, "secret": "SENTINEL"},
        {"_id": "private", "visibility": "PRIVATE", "createTime": datetime(2025, 1, 2, tzinfo=UTC)},
    ])
    db.cover.insert_one({"_id": "poster", "key": "covers/a b.jpg", "secret": "SENTINEL"})
    db.user.insert_one({"_id": "author", "nickname": "Preview author", "token": "SENTINEL"})

    uri = os.environ["MONGODB_URI"]
    monkeypatch.delenv("MONGODB_URI")
    monkeypatch.delenv("MONGODB_DATABASE", raising=False)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    monkeypatch.setenv("V2_PREVIEW_MONGODB_URI", uri)
    monkeypatch.setenv("V2_PREVIEW_MONGODB_DATABASE", db.name)
    monkeypatch.setenv("V2_PREVIEW_COVER_BASE_URL", "https://covers.invalid")
    monkeypatch.setattr(backend_runtime, "_runtime", None)

    listener = PreviewCommands()
    mongo_client = pymongo.MongoClient
    with ExitStack() as clients:
        def preview_client(address, **options):
            assert address == uri
            return clients.enter_context(mongo_client(address, event_listeners=[listener], **options))

        monkeypatch.setattr(pymongo, "MongoClient", preview_client)
        event = {"httpMethod": "GET", "headers": {"Host": "serverless.oneclick.video"},
                 "path": "/video/getPublicVideoList", "queryString": {"skip": "0", "limit": "1"}}
        reply = main_handler(event, None)
        assert reply["statusCode"] == 200
        body = json.loads(reply["body"])
        assert body["code"] == 0
        assert body["data"]["total"] == 1
        (row,) = body["data"]["list"]
        assert (row["id"], row["visibility"]) == ("public", "PUBLIC")
        assert "SENTINEL" not in reply["body"]
        assert row["watchCount"] is None
        assert row["coverUrl"] == "https://covers.invalid/covers/a%20b.jpg"
        assert (row["uploaderId"], row["uploaderName"]) == ("author", "Preview author")
        assert_preview_reads(listener.events, db.name)

        listener.events.clear()
        for path in ("/healthCheck", "/healthz"):
            assert main_handler(event | {"path": path}, None)["statusCode"] == 200
            assert not listener.events
        assert main_handler(event | {"httpMethod": "POST"}, None)["statusCode"] == 403
        assert not listener.events
