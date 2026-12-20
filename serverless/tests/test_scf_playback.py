"""Web playback through the SCF event adapter and real backend dispatch."""

import base64
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from bson import ObjectId
from test_backend_viewing_routing import build

from video_serverless import backend_scf

START = {"watchId": "watch", "videoId": "video", "clientId": "client", "sessionId": "session"}
HEARTBEAT = {"currentTimeMs": 18000, "isPlaying": True, "resolution": "720p", "totalPlayDurationMs": 15000}
EXIT = {"currentTimeMs": 5000, "exitType": "CLOSE_TAB", "resolution": "1080p", "totalPlayDurationMs": 17000}


def event(route, payload, encoded=False):
    body = json.dumps(payload, separators=(",", ":"))
    return {
        "httpMethod": "POST", "path": "/playback/" + route,
        "headers": {"Host": "serverless.oneclick.video", "Content-Type": "application/json"},
        "requestContext": {"sourceIp": "192.0.2.1"},
        "body": base64.b64encode(body.encode()).decode() if encoded else body,
        "isBase64Encoded": encoded,
    }


def send(request):
    response = backend_scf.main_handler(request, None)
    assert response["statusCode"] == 200 and response["isBase64Encoded"] is False
    result = json.loads(response["body"])
    assert result["code"] == 0
    return result.get("data")


@pytest.mark.parametrize("encoded", [False, True], ids=["json", "base64"])
def test_web_beacon_replay(monkeypatch, encoded):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    sessions, database = Mock(), Mock()
    collections = {"playbackSession": sessions, "requestLog": Mock()}
    database.get_collection.side_effect = lambda name, **kwargs: collections[name]
    key = ObjectId()
    record = {}

    def insert(document):
        record.update(document, _id=key)
        return SimpleNamespace(inserted_id=key)

    def find(query, **kwargs):
        assert query == {"_id": key}
        return record.copy()

    def replace(query, document, *, upsert):
        assert query == {"_id": key} and document["_id"] == key and upsert
        record.clear()
        record.update(document)

    sessions.insert_one.side_effect = insert
    sessions.find_one.side_effect = find
    sessions.replace_one.side_effect = replace
    runtime = SimpleNamespace(application=build(lambda: database))
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: runtime)

    session = send(event("start", START))["playbackSessionId"]
    assert session == str(key)
    assert START.items() <= record.items()
    assert record["exitType"] == "PLAYING" and record["heartbeatCount"] == 0
    identity = {"playbackSessionId": session}
    send(event("heartbeat", identity | HEARTBEAT))
    assert record["currentProgressMs"] == record["maxProgressMs"] == 18000
    assert record["heartbeatCount"] == 1 and record["totalPlayDurationMs"] == 15000
    assert record["resolution"] == "720p" and "endTime" not in record

    beacon = event("exit", identity | EXIT, encoded)
    for writes in (2, 3):
        send(beacon)
        sessions.insert_one.assert_called_once()
        assert sessions.replace_one.call_count == writes
        assert START.items() <= record.items()
        assert record["exitType"] == "CLOSE_TAB" and isinstance(record["endTime"], datetime)
        assert record["resolution"] == "1080p" and record["heartbeatCount"] == 1
        assert record["currentProgressMs"] == 5000 and record["maxProgressMs"] == 18000
        assert record["totalPlayDurationMs"] == 17000


def test_preview_blocks_web_playback_before_runtime(monkeypatch):
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    runtime = Mock(side_effect=AssertionError("unexpected runtime initialization"))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    session = {"playbackSessionId": str(ObjectId())}
    exit_report = session | EXIT
    for request in (event("start", START), event("heartbeat", session | HEARTBEAT),
                    event("exit", exit_report), event("exit", exit_report, True)):
        assert backend_scf.main_handler(request, None)["statusCode"] == 403
    runtime.assert_not_called()
