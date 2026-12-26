import json
from unittest.mock import MagicMock

import pytest
from test_preview_projection import PROJECTIONS

from video_serverless import backend_runtime, backend_scf

LIST = "/video/getPublicVideoList"
HEALTH = {"httpMethod": "GET", "path": "/healthz"}
FLAG = "BACKEND_READ_ONLY_PREVIEW"


@pytest.fixture(autouse=True)
def preview(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setattr(backend_runtime, "_runtime", None)


@pytest.mark.parametrize("event", [
    None, {}, {"action": "recover"}, {"path": LIST}, HEALTH | {"path": "/heartbeat/add"},
    HEALTH | {"method": "POST"}, HEALTH | {"requestContext": {"httpMethod": "POST"}},
    HEALTH | {"rawPath": LIST}, HEALTH | {"requestContext": {"http": {"path": LIST}}},
    HEALTH | {"Type": "Timer"}, HEALTH | {"Records": []}, HEALTH | {"action": "recover"},
    HEALTH | {"triggerTime": "now"}, HEALTH | {"payload": {}},
    *(HEALTH | {"httpMethod": method} for method in ("POST", "HEAD", "OPTIONS", "DELETE")),
])
def test_gate(monkeypatch, event):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    assert backend_scf.main_handler(event)["statusCode"] == 403


@pytest.mark.parametrize("fields", [{}, {"body": None}, {"body": ""}])
def test_health(monkeypatch, fields):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    entry = backend_scf.main_handler
    assert entry(HEALTH | fields)["statusCode"] == 200
    assert entry(HEALTH | fields | {"path": "/healthCheck"})["body"].startswith("ok ")
    assert entry(HEALTH | {"headers": {"X-Forwarded-Host": "www.oneclick.video"}})["statusCode"] == 421
    monkeypatch.setenv(FLAG, "invalid")
    with pytest.raises(ValueError, match=FLAG):
        entry(HEALTH)


@pytest.mark.parametrize("fields", [{}, {"body": None}, {"body": ""}])
def test_index_preview(monkeypatch, fields):
    from index import main_handler

    probe = MagicMock()
    monkeypatch.setattr(backend_runtime, "MongoPublicVideoProbe", probe)
    monkeypatch.setenv("MONGODB_URI", "mongodb://legacy.invalid")
    monkeypatch.delenv("V2_PREVIEW_MONGODB_URI", raising=False)
    event = {"httpMethod": "GET", "path": LIST, "headers": {"host": "serverless.oneclick.video"},
             "queryString": {"skip": "2", "limit": "1"}, **fields}
    with pytest.raises(ValueError, match="V2_PREVIEW_MONGODB_URI"):
        main_handler(event)
    probe.assert_not_called()
    monkeypatch.setenv("V2_PREVIEW_MONGODB_URI", "mongodb://readonly.invalid")
    monkeypatch.setenv("V2_PREVIEW_MONGODB_DATABASE", "preview")
    monkeypatch.setenv("V2_PREVIEW_COVER_BASE_URL", "https://covers.invalid")
    video = MagicMock(spec_set=["find", "count_documents"])
    video.count_documents.return_value = 0
    cover = MagicMock(spec_set=["find"])
    collections = {"video": video, "cover": cover}
    probe.return_value.database.return_value.get_collection.side_effect = lambda name, **kw: collections[name]
    reply = main_handler(event, None)
    assert reply["statusCode"] == 200 and not reply["isBase64Encoded"]
    assert json.loads(reply["body"])["data"] == {"list": [], "total": 0}
    probe.assert_called_once_with("mongodb://readonly.invalid", "preview")
    video.find.assert_called_once_with({"visibility": "PUBLIC"}, projection=PROJECTIONS["video"])
    video.find.return_value.sort.return_value.skip.assert_called_once_with(2)


PAGE = {"skip": "2", "limit": "1"}


@pytest.mark.parametrize("query", [
    None, [], "skip=0", {}, {"skip": "0"}, {"limit": "1"},
    *(PAGE | {"limit": value} for value in ("0", -1, "", "1.5", True, None, ["1", "0"], "2147483648")),
    *(PAGE | {"skip": value} for value in ("-1", "bad", [], ["2", "2"], {}, "2147483648")),
])
def test_invalid_page_before_runtime(monkeypatch, query):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    event = HEALTH | {"path": LIST, "queryString": query}
    assert backend_scf.main_handler(event)["statusCode"] == 403


def test_page_source_and_host_priority(monkeypatch):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    event = HEALTH | {"path": LIST, "queryString": PAGE, "rawQueryString": "limit=0"}
    assert backend_scf.main_handler(event)["statusCode"] == 403
    assert backend_scf.main_handler(event | {"headers": {"Host": "oneclick.video"}})["statusCode"] == 421


@pytest.mark.parametrize("query", [
    {"skip": "0", "limit": "2147483647", "keyword": "demo"},
    {"skip": 2, "limit": 1},
])
def test_valid_page_gate(query):
    assert backend_scf._preview_gate(HEALTH | {"path": LIST, "queryString": query}) is None


@pytest.mark.parametrize("path", ["/healthz", "/healthCheck", LIST])
@pytest.mark.parametrize("body", [" ", "{}", {}, [], False, 0, {"bad": 1}, "a"])
def test_preview_body_before_decode_and_runtime(monkeypatch, path, body):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    event = HEALTH | {"path": path, "queryString": PAGE, "body": body, "isBase64Encoded": body == "a"}
    assert backend_scf.main_handler(event | {"headers": {"Host": "oneclick.video"}})["statusCode"] == 421
    assert backend_scf.main_handler(event)["statusCode"] == 403


@pytest.mark.parametrize("path", ["/healthz", "/healthCheck", LIST])
@pytest.mark.parametrize("name", ["Host", "hOsT", "X-Forwarded-Host", "x-FoRwArDeD-hOsT"])
@pytest.mark.parametrize("value", [["oneclick.video"], [], {}, None, False, 0, 1])
def test_preview_host_before_decode_and_runtime(monkeypatch, path, name, value):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    monkeypatch.setattr(backend_scf.base64, "b64decode", lambda *_: pytest.fail("unexpected decode"))
    event = HEALTH | {"path": path, "queryString": PAGE, "headers": {name: value}}
    other = "Host" if name.lower() != "host" else "X-Forwarded-Host"
    mixed = event | {"headers": {name: value, other: "oneclick.video"}}
    assert backend_scf.main_handler(mixed)["statusCode"] == 421
    assert backend_scf.main_handler(event)["statusCode"] == 403
    assert backend_scf.main_handler(event | {"isBase64Encoded": True})["statusCode"] == 403


@pytest.mark.parametrize("keyword", [None, [], ["中文"], {}, 0, 1.5, False, True])
def test_invalid_keyword_before_decode_and_runtime(monkeypatch, keyword):
    monkeypatch.setattr(backend_scf.base64, "b64decode", lambda *_: pytest.fail("unexpected decode"))
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    event = HEALTH | {"path": LIST, "queryString": PAGE | {"keyword": keyword}, "isBase64Encoded": True}
    assert backend_scf.main_handler(event | {"headers": {"Host": "oneclick.video"}})["statusCode"] == 421
    assert backend_scf.main_handler(event)["statusCode"] == 403


@pytest.mark.parametrize("extra", [{}, {"keyword": ""}, {"keyword": " 中文 + 电影 "}])
def test_preview_keyword_passthrough(monkeypatch, extra):
    runtime = MagicMock()
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: runtime)
    dispatch = runtime.application.dispatch
    dispatch.return_value.response = backend_scf.Response.text("ok", 200)
    query = PAGE | extra | {"other": True}
    assert backend_scf.main_handler(HEALTH | {"path": LIST, "queryString": query})["statusCode"] == 200
    assert dispatch.call_args.args[0].parameters == tuple((k, str(v)) for k, v in query.items())


@pytest.mark.parametrize("query", [
    "skip=0&limit=10", "limit=1&skip=2&keyword=", "skip=0&limit=1&keyword=%E4%B8%AD%E6%96%87+%E7%94%B5%E5%BD%B1",
])
def test_preview_accepts_urlencoded_query_string(monkeypatch, query):
    runtime = MagicMock()
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: runtime)
    dispatch = runtime.application.dispatch
    dispatch.return_value.response = backend_scf.Response.text("ok", 200)
    assert backend_scf.main_handler(HEALTH | {"path": LIST, "queryString": query})["statusCode"] == 200
    parsed = backend_scf._parameters({"queryString": query})
    assert dispatch.call_args.args[0].parameters == parsed
    assert dict(parsed)["limit"] in {"10", "1"} and dict(parsed)["skip"] in {"0", "2"}


@pytest.mark.parametrize("query", [
    "skip=0&limit=1&skip=2", "skip=0&limit=1&limit=2", "skip=0&limit=1&keyword=a&keyword=b",
    "skip=0", "limit=1", "skip=-1&limit=1", "skip=0&limit=0", "skip=0&limit=1&skip=2147483648",
])
def test_preview_rejects_ambiguous_or_invalid_urlencoded_query(monkeypatch, query):
    monkeypatch.setattr(backend_scf, "get_runtime", lambda: pytest.fail("unexpected runtime"))
    event = HEALTH | {"path": LIST, "queryString": query}
    assert backend_scf.main_handler(event)["statusCode"] == 403
