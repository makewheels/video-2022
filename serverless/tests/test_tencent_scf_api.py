import base64
import hashlib
import hmac
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import tencent_scf_api as api  # noqa: E402


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_tc3_signature_and_headers_match_spec():
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        seen["body"] = request.data
        seen["timeout"] = timeout
        return FakeResponse(json.dumps({"Response": {"Status": "Active", "RequestId": "r1"}}).encode())

    client = api.Tc3Client("AKIDtest", "SecretKeyTest", clock=lambda: 1700000000, opener=opener, timeout=45)
    result = client.call("GetFunction", {"FunctionName": "video-2022-backend"})
    assert result["Status"] == "Active"
    assert seen["url"] == "https://scf.tencentcloudapi.com/" and seen["timeout"] == 45
    assert seen["headers"]["X-tc-action"] == "GetFunction"
    assert seen["headers"]["X-tc-region"] == "ap-beijing"
    assert seen["headers"]["X-tc-version"] == "2018-04-16"
    assert json.loads(seen["body"]) == {"FunctionName": "video-2022-backend"}

    body_hash = hashlib.sha256(seen["body"]).hexdigest()
    ch = ("content-type:application/json; charset=utf-8\n"
          "host:scf.tencentcloudapi.com\nx-tc-action:getfunction\n")
    cr = f"POST\n/\n\n{ch}\ncontent-type;host;x-tc-action\n{body_hash}"
    scope = "2023-11-14/scf/tc3_request"
    sts = f"TC3-HMAC-SHA256\n1700000000\n{scope}\n" + hashlib.sha256(cr.encode()).hexdigest()

    def hm(k, m):
        return hmac.new(k, m.encode(), hashlib.sha256).digest()

    key = hm(hm(hm(b"TC3SecretKeyTest", "2023-11-14"), "scf"), "tc3_request")
    expected_sig = hmac.new(key, sts.encode(), hashlib.sha256).hexdigest()
    assert seen["headers"]["Authorization"] == (
        f"TC3-HMAC-SHA256 Credential=AKIDtest/{scope}, "
        f"SignedHeaders=content-type;host;x-tc-action, Signature={expected_sig}")


def test_api_errors_never_leak_secret_values_or_urls():
    def error_opener(request, timeout=None):
        return FakeResponse(json.dumps({"Response": {
            "Error": {"Code": "AuthFailure", "Message": "bad credential SecretKeyTest"},
        }}).encode())

    client = api.Tc3Client("AKIDtest", "SecretKeyTest", opener=error_opener)
    with pytest.raises(api.ScfApiError) as info:
        client.call("GetFunction")
    assert "AuthFailure" in str(info.value) and "SecretKeyTest" not in str(info.value)

    def broken_opener(request, timeout=None):
        raise OSError("connection to https://cos.invalid/?Signature=SecretKeyTest failed")

    client2 = api.Tc3Client("AKIDtest", "SecretKeyTest", opener=broken_opener)
    with pytest.raises(api.ScfApiError) as info2:
        client2.call("GetFunction")
    assert "SecretKeyTest" not in str(info2.value) and "cos.invalid" not in str(info2.value)


def test_functions_payload_shapes_and_size_guard(monkeypatch):
    calls = []
    def call(self, action, payload):
        calls.append((action, payload))
        return {"FunctionVersion": "7"}

    client = type("C", (), {"call": call})()
    fns = api.ScfFunctions(client)
    fns.update_code("video-2022-backend", b"zip-bytes")
    assert calls[-1][0] == "UpdateFunctionCode"
    assert base64.b64decode(calls[-1][1]["ZipFile"]) == b"zip-bytes"
    assert calls[-1][1]["Handler"] == "index.main_handler"

    fns.update_environment("video-2022-backend", {"B": "2", "A": "1"}, timeout=60, memory_size=1024)
    payload = calls[-1][1]
    assert payload["Environment"]["Variables"] == [{"Key": "A", "Value": "1"}, {"Key": "B", "Value": "2"}]
    assert payload["ClsLogsetId"] == "" and payload["ClsTopicId"] == ""
    assert fns.publish_version("video-2022-backend", "snap") == "7"

    fns.create("video-2022-watch-formal", b"zip", runtime="python3.13", handler="watch.main",
               description="d", environment={"WATCH_CFG": "fixture"}, timeout=20, memory_size=512)
    created = calls[-1]
    assert created[0] == "CreateFunction" and created[1]["Runtime"] == "python3.13"
    assert created[1]["AutoCreateClsTopic"] == "FALSE" and created[1]["AutoDeployClsTopicIndex"] == "FALSE"
    assert created[1]["ClsLogsetId"] == "" and created[1]["ClsTopicId"] == ""
    assert created[1]["Code"]["ZipFile"] == base64.b64encode(b"zip").decode()

    monkeypatch.setattr(api, "MAX_ZIP_BASE64", 4)
    with pytest.raises(api.ScfApiError):
        fns.update_code("video-2022-backend", b"too-large")


def test_wait_active_polls_and_times_out():
    sequence = iter([
        {"Status": "Updating", "ModTime": "t0"},
        {"Status": "Active", "ModTime": "t0"},
        {"Status": "Active", "ModTime": "t1"},
    ])
    fns = api.ScfFunctions(type("C", (), {"call": lambda *a, **k: next(sequence)})())
    assert fns.wait_active("f", previous_mod_time="t0", sleep=lambda s: None)["ModTime"] == "t1"

    failing = api.ScfFunctions(type("C", (), {"call": lambda *a, **k: {"Status": "UpdateFailed", "ModTime": "t1"}})())
    with pytest.raises(api.ScfApiError):
        failing.wait_active("f", previous_mod_time="t0", sleep=lambda s: None)


def test_download_and_http_helpers_handle_failures():
    with pytest.raises(api.ScfApiError):
        api.download_url("http://cos.invalid/pkg.zip")
    assert api.download_url("https://cos.invalid/pkg.zip", opener=lambda u, timeout: FakeResponse(b"zip")) == b"zip"

    def http_err(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 421, "Misdirected", {}, io.BytesIO(b"misdirected"))

    assert api.http_request("https://x.invalid/a", opener=http_err) == (421, "misdirected")
    assert api.http_request("https://x.invalid/a", opener=lambda *a, **k: (_ for _ in ()).throw(OSError())) == (0, "")


def test_large_zip_uses_cos_staging_and_cleans_up(monkeypatch):
    monkeypatch.setattr(api, "MAX_ZIP_BASE64", 10)
    tc_calls = []
    client = type("C", (), {"call": lambda self, a, p: tc_calls.append((a, p)) or {}})()

    class FakeCos:
        name = "video-2022-code-1253319037"
        region = "ap-beijing"

        def __init__(self):
            self.buckets_ready = 0
            self.objects = {}
            self.deleted = []

        def ensure_bucket(self):
            self.buckets_ready += 1

        def put_object(self, key, data):
            self.objects[key] = data

        def delete_object(self, key):
            self.deleted.append(key)

    cos = FakeCos()
    fns = api.ScfFunctions(client, cos_client=cos)
    archive = b"x" * 64
    fns.update_code("video-2022-backend", archive)
    assert cos.buckets_ready == 1 and len(cos.objects) == 1
    _, payload = tc_calls[-1]
    assert payload["CosBucketName"] == cos.name and payload["CosBucketRegion"] == "ap-beijing"
    assert "ZipFile" not in payload and payload["CosObjectName"].startswith(api.STAGING_KEY_PREFIX)
    fns.cleanup_staged()
    assert cos.deleted == list(cos.objects.keys()) and fns._staged == []


def test_cos_bucket_signs_lifecycle_with_content_md5():
    seen = []

    def opener(request, timeout=None):
        seen.append((request.get_method(), request.full_url, dict(request.header_items()), request.data))
        return FakeResponse(b"")

    cos = api.CosBucket("video-2022-code-1253319037", "ap-beijing", "ak", "sk",
                        clock=lambda: 1700000000, opener=opener)
    cos.ensure_bucket()
    assert seen[0][0] == "PUT" and seen[0][1] == "https://video-2022-code-1253319037.cos.ap-beijing.myqcloud.com/"
    method, url, headers, body = seen[1]
    assert "?lifecycle" in url and body == api.LIFECYCLE_BODY
    assert base64.b64decode(headers["Content-md5"]) == hashlib.md5(body).digest()
    assert headers["Authorization"].startswith("q-sign-algorithm=sha1&q-ak=ak&")


def test_ensure_bucket_tolerates_existing_bucket_409_only():
    import urllib.error

    def owned_409(request, timeout=None):
        body = b"<Error><Code>BucketAlreadyOwnedByYou</Code></Error>"
        raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, io.BytesIO(body))

    cos = api.CosBucket("video-2022-code-1253319037", "ap-beijing", "ak", "sk", opener=owned_409)
    with pytest.raises(api.ScfApiError):
        cos.ensure_bucket()  # first call PUT / gets 409 -> passes; lifecycle PUT also gets 409 -> fails

    for code in (b"BucketAlreadyOwnedByYou", b"BucketAlreadyExists"):
        calls = []

        def mixed(request, timeout=None, code=code):
            calls.append(request.get_method() + request.full_url.split(".com")[-1])
            if len(calls) == 1:
                body = b"<Error><Code>" + code + b"</Code></Error>"
                raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, io.BytesIO(body))
            return FakeResponse(b"")

        cos2 = api.CosBucket("video-2022-code-1253319037", "ap-beijing", "ak", "sk", opener=mixed)
        cos2.ensure_bucket()
        assert len(calls) == 2

    def other_409(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {},
                                     io.BytesIO(b"<Error><Code>OperationAborted</Code></Error>"))

    cos3 = api.CosBucket("video-2022-code-1253319037", "ap-beijing", "ak", "sk", opener=other_409)
    with pytest.raises(api.ScfApiError):
        cos3.ensure_bucket()


def test_publish_version_requires_version_identifier():
    empty = type("C", (), {"call": lambda self, action, payload: {"RequestId": "r"}})()
    with pytest.raises(api.ScfApiError):
        api.ScfFunctions(empty).publish_version("video-2022-backend", "snap")
    legacy = type("C", (), {"call": lambda self, action, payload: {"Version": 3}})()
    assert api.ScfFunctions(legacy).publish_version("video-2022-backend", "snap") == "3"
