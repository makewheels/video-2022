from datetime import UTC, datetime
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient

from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.file_access import FileRedirects
from video_serverless.ports.playback_signatures import AccessClaim

PATH = "/file/access"
NOW = 1700000000000
URL = "https://example.invalid/segment?sig=fixture"


def backend(database, **options):
    return build_backend_application(lambda: database, None, profile="prod", local_clock=datetime.now,
                                     display_timezone=UTC, worker=1, datacenter=1, **options)


@pytest.fixture
def delivery():
    database = Mock()
    database.get_collection.return_value.find_one.return_value = {"_id": "different-user"}
    storage = Mock()
    storage.key_for_file.return_value = "segment.ts"
    storage.sign.return_value = URL
    signatures = HmacAccessSignatures("fixture", lambda: NOW)
    redirects = FileRedirects(storage, storage, signatures)
    app = backend(database, file_redirects=redirects, file_access_events=storage.events)
    with TestClient(create_user_asgi(app), follow_redirects=False) as client:
        yield client, storage, database, signatures


def params(signatures, timestamp=NOW):
    claim = AccessClaim("private-video", "client", "session", "720p", "file", str(timestamp), "nonce")
    return dict(videoId=claim.video_id, clientId=claim.client_id, sessionId=claim.session_id,
                resolution=claim.resolution, fileId=claim.file_id, timestamp=claim.timestamp,
                nonce=claim.nonce, sign=signatures.sign(claim))


@pytest.mark.parametrize("method,offset", [("GET", -300000), ("HEAD", 300000)])
def test_redirect_with_original_claim_even_for_other_user(delivery, method, offset):
    client, storage, database, signatures = delivery
    query = list(params(signatures, NOW + offset).items()) + [("videoId", "ignored")]
    response = client.request(method, PATH, params=query, headers={"token": "different-user"})
    assert response.status_code == 302 and response.headers["Location"] == URL
    assert response.headers["Content-Type"] == "application/json"
    if method == "HEAD":
        assert response.content == b"" and int(response.headers["Content-Length"]) > 0
    else:
        assert response.json() == {"code": 0, "data": None, "message": "success"}
    assert [entry[0] for entry in storage.mock_calls] == ["events.record", "key_for_file", "sign"]
    assert storage.mock_calls[-1] == call.sign("segment.ts", 10800)
    assert [entry.args[0] for entry in database.get_collection.call_args_list] == ["user"]


@pytest.mark.parametrize("changes,offset,code", [
    ({}, -300001, 35), ({}, 300001, 35), ({"videoId": "other"}, 0, 35),
    ({"clientId": "other"}, 0, 35), ({"sessionId": "other"}, 0, 35), ({}, 0, 31),
])
def test_bad_claim_before_missing_file(delivery, changes, offset, code):
    client, storage, database, signatures = delivery
    storage.key_for_file.return_value = None
    response = client.get(PATH, params=params(signatures, NOW + offset) | changes)
    assert response.status_code == 200 and "Location" not in response.headers
    assert response.json() == {"code": code, "message": {35: "文件访问签名无效", 31: "文件不存在"}[code], "data": None}
    assert [entry[0] for entry in storage.mock_calls] == (["events.record", "key_for_file"] if code == 31 else [])
    assert database.get_collection.call_args_list == [call("exceptionLog")]
    entry = database.get_collection.return_value.insert_one.call_args.args[0]
    assert entry.get("exceptionMessage") == ("文件访问签名已过期" if offset else None)


@pytest.mark.parametrize("missing", ["resolution", "fileId", "timestamp", "nonce", "sign"])
def test_missing_parameter_precedes_expiry(delivery, missing):
    client, storage, _, signatures = delivery
    query = params(signatures, 0)
    del query[missing]
    response = client.get(PATH, params=query)
    assert response.status_code == 200 and response.json()["code"] == 1
    assert not storage.mock_calls


def test_disabled_by_default():
    database = Mock()
    with TestClient(create_user_asgi(backend(database))) as client:
        assert client.get(PATH).status_code == 404
    database.get_collection.assert_not_called()
