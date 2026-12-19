"""Exercise the existing isolated HTTP entry points without sockets or cloud services."""

import base64
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient
from test_user_mongo_reads import golden_document
from test_user_reads import ROOT

from video_serverless import backend_fc
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application


@pytest.fixture(params=["asgi", "fc"])
def composed(request, monkeypatch):
    database = Mock()
    database.get_collection.side_effect = lambda name, **options: getattr(database, name)
    urls = Mock()
    application = build_backend_application(
        database_provider=lambda: database, urls=urls, profile="prod", local_clock=datetime.now,
        display_timezone=UTC, worker=1, datacenter=1,
    )
    base_url = "https://backend.invalid"
    if request.param == "asgi":
        with TestClient(create_user_asgi(application), base_url=base_url) as client:
            def send(path, *, query="", headers=None, method="GET"):
                suffix = "?" + query if query else ""
                response = client.request(method, path + suffix, headers=headers)
                return response.status_code, response.headers, response.content

            yield database, urls, send
        return

    runtime = SimpleNamespace(application=application, base_url=base_url)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)

    def send(path, *, query="", headers=None, method="GET"):
        response = backend_fc.handler({
            "requestContext": {"http": {"method": method, "path": path, "sourceIp": "192.0.2.1"}},
            "rawQueryString": query,
            "headers": headers or {},
        }, None)
        body = response["body"]
        content = base64.b64decode(body) if response["isBase64Encoded"] else body.encode("utf-8")
        return response["statusCode"], {k.lower(): v for k, v in response["headers"].items()}, content

    yield database, urls, send


@pytest.mark.parametrize(("query", "phone"), [
    ("phone=00000000000", "00000000000"),
    ("phone=%2B%E7%94%B2+%252B&phone=&phone=%26", "+甲 %2B,,&"),
])
def test_request_code_binds_encoded_phone_and_preserves_raw_query(composed, query, phone):
    database, urls, send = composed
    database.verification_codes.find_one.return_value = None

    status, headers, content = send("/user/requestVerificationCode", query=query)

    assert (status, headers["content-type"], json.loads(content)) == (
        200, "application/json", {"code": 0, "message": "success", "data": None},
    )
    database.verification_codes.find_one.assert_called_once_with({"phone": phone}, {"_id": 1})
    assert database.verification_codes.insert_one.call_args.args[0]["phone"] == phone
    assert database.requestLog.insert_one.call_args.args[0]["request"]["queryString"] == query
    urls.sign.assert_not_called()


@pytest.mark.parametrize(("query", "phone", "code"), [
    ("phone=00000000000&code=0042", "00000000000", "0042"),
    ("phone=%2Bfixture&phone=two&code=00%2B%25&code=%E7%A0%81+%26", "+fixture,two", "00+%,码 &"),
])
def test_submit_code_uses_decoded_strings_and_rotates_token(composed, query, phone, code):
    database, urls, send = composed
    user = golden_document() | {"phone": phone}
    database.verification_codes.find_one.return_value = {"code": code}
    database.id_counters.find_one_and_update.return_value = {"counter": 4096}
    database.user.find_one.return_value = user
    database.wallet.find_one.return_value = {"_id": "existing-wallet"}

    status, headers, content = send("/user/submitVerificationCode", query=query)

    result = json.loads(content)
    assert (status, headers["content-type"], result["code"], result["message"]) == (
        200, "application/json", 0, "success",
    )
    database.verification_codes.find_one.assert_called_once_with({"phone": phone})
    database.verification_codes.delete_many.assert_called_once_with({"phone": phone})
    database.user.find_one.assert_called_once_with({"phone": phone}, max_time_ms=1000)
    token = result["data"]["token"]
    assert token.isascii() and token.isdigit() and token != user["token"]
    assert database.user.replace_one.call_args.args[1]["token"] == token
    database.wallet.insert_one.assert_not_called()
    urls.sign.assert_not_called()


@pytest.mark.parametrize("signed", [False, True])
def test_profile_uses_legacy_header_and_matches_java_golden(composed, signed):
    database, urls, send = composed
    user = golden_document() | {"avatarFileId": "fixture-avatar"}
    database.user.find_one.return_value = user
    database.file.find_one.return_value = {"key": "avatar/fixture-avatar"} if signed else None
    urls.sign.return_value = "https://example.invalid/signed-avatar.png"
    case = "profile-signed" if signed else "profile-fallback"
    expected = json.loads((ROOT / "contracts/profile-read" / (case + ".json")).read_text())

    status, headers, content = send(
        "/user/getMyProfile", query="token=ignored", headers={"ToKeN": user["token"]},
    )

    assert {"status": status, "contentType": headers["content-type"], "body": json.loads(content)} == expected
    assert database.user.find_one.call_args_list[0].args[0] == {"token": user["token"]}
    database.user.replace_one.assert_not_called()
    if signed:
        urls.sign.assert_called_once_with("avatar/fixture-avatar", 86400)
    else:
        urls.sign.assert_not_called()


def test_cross_origin_preflight_does_not_grant_profile_access(composed):
    database, _, send = composed
    headers = {"Origin": "https://fixture.invalid", "Access-Control-Request-Method": "GET",
               "Access-Control-Request-Headers": "token"}
    status, response_headers, content = send("/user/getMyProfile", method="OPTIONS", headers=headers)
    assert status == 401
    assert json.loads(content) == {"code": 401, "message": "请先登录"}
    assert "access-control-allow-origin" not in response_headers
    database.user.find_one.assert_not_called()
    database.requestLog.insert_one.assert_not_called()

    status, response_headers, content = send("/client/requestClientId", method="OPTIONS", headers=headers)
    assert status == 200 and content == b""
    assert response_headers["access-control-allow-origin"] == "*"
    assert response_headers["access-control-allow-headers"] == "token"
    database.client.insert_one.assert_not_called()
