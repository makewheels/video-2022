"""Tencent Cloud SCF shell: API Gateway event mapping and response passthrough."""

import base64
import glob
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import video_serverless.backend_runtime as backend_runtime
import video_serverless.backend_scf as scf
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult
from video_serverless.video_admin_application import DELETE, DETAIL, INFO, RAW_DOWNLOAD, SETTINGS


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


def test_scf_restores_camel_case_query_keys_lowercased_by_function_url(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    runtime = StubRuntime()
    monkeypatch.setattr(scf, "get_runtime", lambda: runtime)
    # Captured from the real function URL event: dict keys are lower case, values decoded.
    event = {
        "httpMethod": "GET", "path": "/file/access",
        "headers": {"x-scf-remote-addr": "203.0.113.9", "x-scf-request-id": "fixture-request"},
        "queryString": {"videoid": "v1", "clientid": "c1", "sessionid": "s1", "resolution": "720p",
                        "fileid": "f1", "timestamp": "123", "nonce": "n1", "sign": "a+b="},
    }
    reply = scf.main_handler(event, None)
    assert reply["statusCode"] == 201
    request, _ = runtime.application.seen[0]
    assert request.parameters == (("videoId", "v1"), ("clientId", "c1"), ("sessionId", "s1"),
                                  ("resolution", "720p"), ("fileId", "f1"), ("timestamp", "123"),
                                  ("nonce", "n1"), ("sign", "a+b="))
    assert request.first_parameter("fileId") == "f1" and request.first_parameter("sign") == "a+b="
    assert request.raw_query == ("videoId=v1&clientId=c1&sessionId=s1&resolution=720p&fileId=f1"
                                 "&timestamp=123&nonce=n1&sign=a%2Bb%3D")
    assert request.remote_addr == "203.0.113.9"


def test_scf_keeps_unknown_query_keys_and_recomputes_raw_query(monkeypatch):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    runtime = StubRuntime()
    monkeypatch.setattr(scf, "get_runtime", lambda: runtime)
    event = {
        "httpMethod": "GET", "path": "/video/getPublicVideoList",
        "headers": {"Host": "serverless.oneclick.video"},
        "queryString": {"skip": "0", "limit": "1", "keyword": "游泳", "customKey": "x"},
    }
    scf.main_handler(event, None)
    request, _ = runtime.application.seen[0]
    assert request.parameters == (("skip", "0"), ("limit", "1"), ("keyword", "游泳"), ("customKey", "x"))
    assert request.raw_query == "skip=0&limit=1&keyword=%E6%B8%B8%E6%B3%B3&customKey=x"
    assert request.remote_addr == ""


@pytest.mark.parametrize("path,query,expected", [
    ("/watchController/getWatchInfo", "watchid=2UCFQ8&clientid=c1&sessionid=s1&token=t",
     (("watchId", "2UCFQ8"), ("clientId", "c1"), ("sessionId", "s1"), ("token", "t"))),
    ("/watchController/getM3u8Content.m3u8",
     "videoid=v1&clientid=c1&sessionid=s1&transcodeid=tr1&resolution=720p&playbacktime=1&playbacknonce=n&playbacksign=s",
     (("videoId", "v1"), ("clientId", "c1"), ("sessionId", "s1"), ("transcodeId", "tr1"),
      ("resolution", "720p"), ("playbackTime", "1"), ("playbackNonce", "n"), ("playbackSign", "s"))),
    ("/watchController/addWatchLog", "videoid=v1&clientid=c1&sessionid=s1&videostatus=READY",
     (("videoId", "v1"), ("clientId", "c1"), ("sessionId", "s1"), ("videoStatus", "READY"))),
    ("/comment/getCommentList", "videoid%5B%5D=v1&parentid%5B%5D=p1&pagesize=20",
     (("videoId[]", "v1"), ("parentId[]", "p1"), ("pageSize", "20"))),
    ("/exceptionLog/getById", "exceptionlogid%5B%5D=e1", (("exceptionLogId[]", "e1"),)),
    ("/bill/getMyBillList", "starttime=1&endtime=2", (("startTime", "1"), ("endTime", "2"))),
    ("/user/getUserById", "userid=u1&token=t", (("userId", "u1"), ("token", "t"))),
    ("/video/getVideoDetail", "videoid=v1", (("videoId", "v1"),)),
])
def test_scf_restores_all_camel_case_query_keys_from_function_url(monkeypatch, path, query, expected):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    runtime = StubRuntime()
    monkeypatch.setattr(scf, "get_runtime", lambda: runtime)
    event = {
        "httpMethod": "GET", "path": path,
        "headers": {"x-scf-remote-addr": "203.0.113.9"},
        "queryString": query,
    }
    scf.main_handler(event, None)
    request, _ = runtime.application.seen[0]
    assert request.parameters == expected


def test_scf_query_name_map_covers_all_camel_case_route_parameters():
    """Every camelCase query parameter bound by the backend must survive SCF's key lowercasing."""
    root = Path(__file__).resolve().parents[1] / "src" / "video_serverless"
    names = set()
    for file in glob.glob(str(root / "*.py")):
        source = Path(file).read_text()
        for match in re.finditer(
            r'(?:first_parameter|_parameter|_integer|_string|_time_parameter|_required|_request_param_name)'
            r'\s*\([^)]*?["\']([A-Za-z0-9_\[\]]+)["\']', source
        ):
            names.add(match.group(1))
        for match in re.finditer(r'for name in \((.*?)\)', source, re.S):
            names.update(re.findall(r'["\']([A-Za-z0-9_\[\]]+)["\']', match.group(1)))
    camel = {name for name in names if any(char.isupper() for char in name)}
    missing = {name for name in camel if name.removesuffix("[]").lower() not in scf._QUERY_NAMES}
    assert missing == set()


def test_video_detail_flag_is_opt_in_and_read_only(monkeypatch):
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    db = SimpleNamespace(with_options=lambda **options: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    config = dict(BACKEND_READ_ONLY_PREVIEW="false", MONGODB_URI="mongodb://localhost", MONGODB_DATABASE="fixture",
                  OSS_BUCKET="fixture", OSS_ENDPOINT="https://objects.invalid", OSS_ACCESS_KEY_ID="fixture",
                  OSS_ACCESS_KEY_SECRET="fixture", CALLBACK_SECRET="fixture",
                  PUBLIC_BASE_URL="https://backend.invalid", COVER_ACCESS_BASE_URL="https://covers.invalid",
                  TRANSCODE_CPU_URL="https://cpu.invalid", TRANSCODE_GPU_URL="https://gpu.invalid",
                  TRANSCODE_INVOKE_SECRET="fixture")
    default = backend_runtime.build_from_env(config).application
    assert DETAIL not in default.routing.methods
    config["ENABLE_VIDEO_DETAIL"] = "true"
    enabled = backend_runtime.build_from_env(config).application
    assert enabled.routing.methods.get(DETAIL) == "GET"
    assert enabled.routing.protected.isdisjoint({DETAIL, INFO, SETTINGS, DELETE, RAW_DOWNLOAD})
    assert not enabled.routing.methods.keys() & {INFO, SETTINGS, DELETE, RAW_DOWNLOAD}


def test_scf_healthz_does_not_build_runtime(monkeypatch):
    def explode():
        raise AssertionError("runtime must stay lazy")

    monkeypatch.setattr(scf, "get_runtime", explode)
    reply = scf.main_handler({"path": "/healthz", "httpMethod": "GET"}, None)
    assert reply["statusCode"] == 200 and reply["body"] == '{"status":"ok"}'
