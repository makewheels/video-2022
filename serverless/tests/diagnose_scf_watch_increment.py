"""Run explicitly with pytest -s. Report retry outcomes without blessing partial writes."""

import json
from unittest.mock import MagicMock

import pytest
from pymongo.errors import AutoReconnect
from test_backend_runtime import config as config
from test_fc_watch_notify import database as database
from test_scf_watch_notify import QUERY, invoke
from test_scf_watch_notify import entry as entry
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless import backend_runtime


@pytest.fixture(params=["double", "mongo"])
def storage(request):
    if request.param == "mongo":
        return request.getfixturevalue("isolated_database")

    db = MagicMock()
    events = []
    video = {}

    def apply_increment(query, change, **kwargs):
        assert query == {"_id": QUERY["videoId"]}
        video["watch"]["watchCount"] += change["$inc"]["watch.watchCount"]
        return video

    db.video.insert_one.side_effect = video.update
    db.video.find_one.side_effect = lambda *args, **kwargs: video
    db.video.find_one_and_update.side_effect = apply_increment
    db.watchLog.insert_one.side_effect = events.append
    db.watchLog.find_one.side_effect = lambda query, *args, **kwargs: next(
        (row for row in events if query.items() <= row.items()), None)
    db.watchLog.count_documents.side_effect = lambda query: sum(query.items() <= row.items() for row in events)
    return db


@pytest.mark.parametrize("fault", ["control", "before", "lost-response"])
def test_increment_boundary(storage, entry, database, monkeypatch, fault):
    db = storage
    _, post = entry
    db.watchLog.delete_many({})
    db.video.delete_many({})
    db.video.insert_one({"_id": QUERY["videoId"], "title": "fixture-title", "status": "READY",
                         "watch": {"watchCount": 0}})
    database.watchLog.find_one.side_effect = db.watchLog.find_one
    database.watchLog.insert_one.side_effect = db.watchLog.insert_one
    database.video.find_one.side_effect = db.video.find_one
    update = database.video.find_one_and_update
    injections = []

    def increment(*args, **kwargs):
        if fault == "control" or injections:
            return db.video.find_one_and_update(*args, **kwargs)
        assert db.watchLog.count_documents(QUERY) == 1
        if fault == "lost-response":
            db.video.find_one_and_update(*args, **kwargs)
        assert db.video.find_one()["watch"]["watchCount"] == int(fault == "lost-response")
        injections.append(fault)
        raise AutoReconnect("synthetic increment failure")

    update.side_effect = increment

    def observe():
        result = invoke()
        return dict(http=result["statusCode"], code=json.loads(result["body"])["code"],
                    events=db.watchLog.count_documents(QUERY), increments=update.call_count,
                    count=db.video.find_one()["watch"]["watchCount"], posts=post.call_count,
                    cards=sum("content" in call.args[1] for call in post.call_args_list))

    first = observe()
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    retry = observe()
    print(f"{fault}: {first} -> {retry}")
    assert injections == ([] if fault == "control" else [fault])
    assert database.watchLog.find_one.call_args.args[0] == QUERY
    assert database.watchLog.find_one.call_count >= 2
    assert first["events"] == retry["events"] == 1
    assert first["count"] <= retry["count"] <= 1
    assert retry["cards"] <= 1
    if fault == "control":
        assert first == retry == dict(http=200, code=0, events=1, increments=1, count=1, posts=2, cards=1)
    elif retry["code"] == 0 and retry["count"] != 1:
        print("UNDERCOUNT: retry acknowledged without a counted visit")
