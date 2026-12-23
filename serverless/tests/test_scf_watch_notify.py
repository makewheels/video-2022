"""Exercise the packaged SCF entry with fixture services only."""

import json
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from test_backend_runtime import config as config
from test_fc_watch_notify import KEYS, OPTIONS
from test_fc_watch_notify import database as database

from index import main_handler
from video_serverless import backend_runtime
from video_serverless.watch_log_application import WATCH_LOG_ROUTE

HOST = "serverless.oneclick.video"
QUERY = {"videoId": "video", "sessionId": "session", "videoStatus": "READY"}


def invoke():
    return main_handler({"httpMethod": "GET", "path": WATCH_LOG_ROUTE, "headers": {"Host": HOST},
                         "requestContext": {"sourceIp": "192.0.2.1"}, "queryString": QUERY.copy()}, None)


@pytest.fixture
def entry(config, database, monkeypatch):
    env = config | OPTIONS | {"PUBLIC_BASE_URL": "https://" + HOST}
    monkeypatch.setattr(backend_runtime.os, "environ", env)
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    post = MagicMock(side_effect=[{"tenant_access_token": "temporary-fixture"}, {}])
    monkeypatch.setattr("video_serverless.adapters.feishu_watch._post", post)
    return env, post


@pytest.mark.parametrize("race", [False, True], ids=["replay", "duplicate-key"])
def test_ready_once_across_cold_starts(entry, database, monkeypatch, race):
    _, post = entry
    assert json.loads(invoke()["body"])["code"] == 0
    assert post.call_count == 2
    identity = database.watchLog.insert_one.call_args.args[0]["_id"]
    assert isinstance(identity, ObjectId)

    monkeypatch.setattr(backend_runtime, "_runtime", None)
    existing = {"_id": identity}
    database.watchLog.find_one.side_effect = [None, existing] if race else [existing]
    if race:
        database.watchLog.insert_one.side_effect = DuplicateKeyError("same visit")
    assert json.loads(invoke()["body"])["code"] == 0
    assert database.watchLog.insert_one.call_count == (2 if race else 1)
    assert database.watchLog.insert_one.call_args.args[0]["_id"] == identity
    assert database.watchLog.find_one.call_count == (3 if race else 2)
    assert all(call.args[0] == QUERY for call in database.watchLog.find_one.call_args_list)
    database.video.find_one_and_update.assert_called_once()
    assert post.call_count == 2
    assert HOST in post.call_args.args[1]["content"]


@pytest.mark.parametrize("missing", [(), ("ENABLE_WATCH_LOG",), ("ENABLE_FEISHU_WATCH_NOTIFY",), (KEYS[0],)])
def test_opt_in(entry, database, missing):
    env, post = entry
    for key in missing or ("ENABLE_WATCH_LOG", "ENABLE_FEISHU_WATCH_NOTIFY"):
        del env[key]
    result = invoke()
    if "ENABLE_WATCH_LOG" in env:
        assert json.loads(result["body"])["code"] == 0
        database.watchLog.insert_one.assert_called_once()
        database.video.find_one_and_update.assert_called_once()
    else:
        assert result["statusCode"] == 404
        database.watchLog.insert_one.assert_not_called()
        database.video.find_one_and_update.assert_not_called()
    post.assert_not_called()


def test_preview_denies_before_runtime(entry, database):
    env, post = entry
    env["BACKEND_READ_ONLY_PREVIEW"] = "true"
    assert invoke()["statusCode"] == 403
    assert backend_runtime._runtime is None
    assert not database.mock_calls
    post.assert_not_called()
