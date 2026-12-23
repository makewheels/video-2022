"""Android WatchRepository requests through SCF, with in-memory collections."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from bson import ObjectId
from test_backend_viewing_routing import build, golden_document
from test_scf_playback import send

from video_serverless import backend_scf


def request(client, position_ms=None, status="PLAYING", token=None, video="video"):
    ids = {"videoId": video, "clientId": client}
    headers = {"Host": "serverless.oneclick.video", "clientId": client, "sessionId": "s-" + client}
    if token:
        headers["token"] = token
    event = {"headers": headers, "requestContext": {"sourceIp": "192.0.2.1"}}
    if position_ms is None:
        return event | {"httpMethod": "GET", "path": "/progress/getProgress", "queryString": ids}
    headers["Content-Type"] = "application/json; charset=UTF-8"
    body = ids | {
        "sessionId": headers["sessionId"], "videoStatus": "READY", "playerProvider": "ANDROID_EXOPLAYER",
        "clientTime": "2026-12-21T01:02:03.456Z", "type": "TIMER", "playerTime": position_ms // 1000,
        "playerStatus": status, "playerVolume": 0.75,
    }
    return event | {"httpMethod": "POST", "path": "/heartbeat/add", "body": json.dumps(body)}


@pytest.fixture
def storage(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    collections = {name: Mock() for name in ("heartbeat", "progress", "requestLog", "user")}
    database = Mock()
    database.get_collection.side_effect = lambda name, **kwargs: collections[name]
    records = {}

    def find(query, **kwargs):
        return next((doc.copy() for doc in records.values() if query.items() <= doc.items()), None)

    def insert(document):
        key = ObjectId()
        records[key] = document | {"_id": key}

    def replace(query, document, *, upsert):
        assert upsert and query["_id"] == document["_id"] in records
        records[document["_id"]] = document.copy()

    progress = collections["progress"]
    progress.find_one.side_effect = find
    progress.insert_one.side_effect = insert
    progress.replace_one.side_effect = replace
    runtime = SimpleNamespace(application=build(lambda: database))
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: runtime)
    return collections


def test_android_anonymous_resume(storage):
    assert send(request("a", 18987)) is None
    heartbeat = storage["heartbeat"].insert_one.call_args.args[0]
    assert heartbeat["playerTime"] == 18 and heartbeat["playerStatus"] == "PLAYING"
    assert heartbeat["playerProvider"] == "ANDROID_EXOPLAYER" and "event" not in heartbeat
    assert send(request("b")) is None
    assert send(request("a", video="other")) is None
    send(request("b", 7000))
    send(request("a", 22000, "PAUSED"))
    assert storage["heartbeat"].insert_one.call_count == 3
    for client, expected in (("a", 18000), ("b", 7000)):
        data = send(request(client))
        assert type(data["progressInMillis"]) is int and data["progressInMillis"] == expected
        assert data["clientId"] == client and data["sessionId"] == "s-" + client


def test_android_conversion_is_scoped(storage):
    event = request("a", 12000)
    body = json.loads(event["body"])
    for changes in ({"playerProvider": "WEB"}, {"playerTime": 2**63 - 1}, {"playerTime": -1}):
        send(event | {"body": json.dumps(body | changes)})
    storage["progress"].insert_one.assert_not_called()
    send(event | {"body": json.dumps(body | {"playerStatus": "playing", "playerTime": 12345})})
    assert send(request("a"))["progressInMillis"] == 12345


def test_android_same_viewer_resumes_across_clients(storage):
    user = golden_document()
    storage["user"].find_one.return_value = user
    token = user["token"]
    send(request("a", 10000, token=token))
    assert send(request("b", token=token))["progressInMillis"] == 10000
    send(request("b", 42000, token=token))
    data = send(request("a", token=token))
    assert data["viewerId"] == str(user["_id"]) and data["progressInMillis"] == 42000
    assert data["sessionId"] == "s-b"
    storage["progress"].insert_one.assert_called_once()


def test_preview_rejects_android_heartbeat(monkeypatch):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    runtime = Mock(side_effect=AssertionError("unexpected runtime initialization"))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    assert backend_scf.main_handler(request("a", 18000), None)["statusCode"] == 403
    runtime.assert_not_called()
