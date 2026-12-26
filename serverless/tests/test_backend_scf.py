"""Tencent Cloud SCF shell: API Gateway event mapping and response passthrough."""

import base64

import pytest

import video_serverless.backend_scf as scf
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult


class StubApplication:
    def __init__(self):
        self.seen = []

    def dispatch(self, request, body):
        self.seen.append((request, body))
        return CycleResult(
            Response(201, b'{"ok":true}', {"Content-Type": "application/json", "X-Test": "1"}), "skipped")


class StubRuntime:
    def __init__(self):
        self.application = StubApplication()


@pytest.mark.parametrize("flag", [None, "false"])
def test_scf_maps_api_gateway_event_and_response(monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    else:
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", flag)
    runtime = StubRuntime()
    monkeypatch.setattr(scf, "get_runtime", lambda: runtime)
    event = {
        "httpMethod": "POST", "path": "/video/getPublicVideoList",
        "headers": {"Host": "video-2022.apigw.tencentcs.com", "Token": "t"},
        "queryString": {"a": "1", "b": ["2", "3"]},
        "body": base64.b64encode(b'{"x":1}').decode(), "isBase64Encoded": True,
        "requestContext": {"sourceIp": "203.0.113.9"},
    }
    reply = scf.main_handler(event, None)
    assert reply == {"isBase64Encoded": False, "statusCode": 201,
                     "headers": {"Content-Type": "application/json", "X-Test": "1"}, "body": '{"ok":true}'}
    request, body = runtime.application.seen[0]
    assert (request.method, request.path, body) == ("POST", "/video/getPublicVideoList", b'{"x":1}')
    assert request.parameters == (("a", "1"), ("b", "2"), ("b", "3"))
    assert request.remote_addr == "203.0.113.9"
    assert request.url == "https://video-2022.apigw.tencentcs.com/video/getPublicVideoList"
    assert request.first_header("token") == "t"


def test_scf_maps_urlencoded_query_string_from_function_url(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    runtime = StubRuntime()
    monkeypatch.setattr(scf, "get_runtime", lambda: runtime)
    event = {
        "httpMethod": "GET", "path": "/file/access",
        "headers": {"Host": "serverless.oneclick.video"},
        "queryString": "resolution=720p&fileId=f1&nonce=n&sign=a%2Bb%3D&timestamp=123",
        "requestContext": {"sourceIp": "203.0.113.9"},
    }
    reply = scf.main_handler(event, None)
    assert reply["statusCode"] == 201
    request, _ = runtime.application.seen[0]
    assert request.parameters == (("resolution", "720p"), ("fileId", "f1"), ("nonce", "n"),
                                  ("sign", "a+b="), ("timestamp", "123"))
    assert request.raw_query == "resolution=720p&fileId=f1&nonce=n&sign=a%2Bb%3D&timestamp=123"
    assert request.url == "https://serverless.oneclick.video/file/access"


def test_scf_healthz_does_not_build_runtime(monkeypatch):
    def explode():
        raise AssertionError("runtime must stay lazy")

    monkeypatch.setattr(scf, "get_runtime", explode)
    reply = scf.main_handler({"path": "/healthz", "httpMethod": "GET"}, None)
    assert reply["statusCode"] == 200 and reply["body"] == '{"status":"ok"}'
