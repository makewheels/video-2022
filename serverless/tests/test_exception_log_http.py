from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from bson import ObjectId
from bson.codec_options import CodecOptions
from bson.int64 import Int64
from starlette.testclient import TestClient
from test_backend_viewing_routing import build
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_exception_journal import MongoExceptionJournal
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.exception_log_application import LOOKUP
from video_serverless.ports.exception_journal import ExceptionEntry

CREATED = datetime(2024, 1, 2, 3, 4, 5, 678000, tzinfo=UTC)
HEX = "abcdef0123456789abcdef00"
DATE = "2024-01-02T03:04:05.678Z"


@pytest.fixture
def composed():
    exceptions, requests, users = Mock(), Mock(), Mock()
    users.find_one.return_value = None
    database = Mock()
    collections = {"exceptionLog": exceptions, "requestLog": requests, "user": users}
    database.get_collection.side_effect = lambda name, **options: collections[name]
    with TestClient(create_user_asgi(build(lambda: database))) as http:
        yield http, exceptions, requests


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_lookup_uses_exact_bson_filter_and_public_result(composed, method):
    http, exceptions, requests = composed
    key = ObjectId(HEX)
    exceptions.find_one.return_value = {
        "_id": key, "createTime": CREATED, "exceptionStackTrace": "fixture trace",
        "systemErrorCode": 31, "systemErrorMessage": "fixture error", "ignored": "value",
    }
    response = http.request(method, LOOKUP, params={"exceptionLogId": HEX.upper()}, headers={"token": "fixture"})
    exceptions.find_one.assert_called_once_with({"_id": key})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"code": 0, "message": "success", "data": {
        "id": HEX, "systemErrorCode": 31, "systemErrorMessage": "fixture error",
        "exceptionMessage": None, "exceptionStackTrace": "fixture trace", "createTime": DATE,
    }}
    raw, = requests.insert_one.call_args.args
    assert raw["requestPath"] == LOOKUP
    assert raw["request"]["method"] == method
    assert raw["request"]["queryString"] == f"exceptionLogId={HEX.upper()}"
    assert raw["response"] == {"httpStatus": 200}
    assert raw["startTime"].tzinfo is UTC and raw["endTime"].tzinfo is UTC
    assert isinstance(raw["timeCost"], Int64)


@pytest.mark.parametrize(("params", "identifier"), [
    ([("exceptionLogId", "a"), ("exceptionLogId", "b")], "a,b"),
    ({"exceptionLogId": ""}, ""),
    ({"exceptionLogId": "  fixture  ", "exceptionLogId[]": "other"}, "  fixture  "),
    ({"exceptionLogId": "abcdef0123456789abcdef  "}, "abcdef0123456789abcdef  "),
    ({"exceptionLogId[]": "fixture"}, "fixture"),
    ({"exceptionLogId": "fixture", "skip": "-1", "limit": "0"}, "fixture"),
    ({"exceptionLogId": "fixture", "page": "2147483648", "size": "invalid", "systemErrorCode": "31"}, "fixture"),
])
def test_binding_boundaries_and_no_pagination_or_extra_filters(composed, params, identifier):
    http, exceptions, _ = composed
    exceptions.find_one.return_value = None
    response = http.get(LOOKUP, params=params)
    assert response.json() == {"code": 0, "message": "success", "data": None}
    exceptions.find_one.assert_called_once_with({"_id": identifier})


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_form_values_follow_query_values_without_changing_raw_query(composed, method):
    http, exceptions, requests = composed
    exceptions.find_one.return_value = None
    response = http.request(method, LOOKUP, params={"exceptionLogId": "a"}, data={"exceptionLogId": "b"})
    assert response.json()["code"] == 0
    exceptions.find_one.assert_called_once_with({"_id": "a,b"})
    raw, = requests.insert_one.call_args.args
    assert raw["request"]["queryString"] == "exceptionLogId=a"
    assert "body" not in raw["request"]


def test_missing_id_is_journaled_as_generic_exception_and_json_does_not_bind(composed):
    http, exceptions, requests = composed
    response = http.post(LOOKUP, json={"exceptionLogId": "body-only"})
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": "未知错误", "data": None}
    exceptions.find_one.assert_not_called()
    raw, = exceptions.insert_one.call_args.args
    assert raw["exceptionMessage"] == (
        "Required request parameter 'exceptionLogId' for method parameter type String is not present"
    )
    assert "ValueError" in raw["exceptionStackTrace"]
    assert raw["createTime"].tzinfo is UTC
    assert "systemErrorCode" not in raw and "systemErrorMessage" not in raw
    requests.insert_one.assert_called_once()


def test_head_looks_up_id_but_options_uses_shared_routing(composed):
    http, exceptions, requests = composed
    exceptions.find_one.return_value = None
    head = http.head(LOOKUP, params={"exceptionLogId": "fixture"})
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-type"] == "application/json"
    assert int(head.headers["content-length"]) > 0
    options = http.options(LOOKUP)
    assert options.status_code == 200 and options.content == b""
    assert options.headers["allow"] == "GET,HEAD,POST,PUT,PATCH,DELETE,OPTIONS"
    exceptions.find_one.assert_called_once_with({"_id": "fixture"})
    assert [call.args[0]["request"]["method"] for call in requests.insert_one.call_args_list] == ["HEAD", "OPTIONS"]


def test_missing_timestamp_uses_injected_clock_but_bson_null_is_preserved():
    database = Mock()
    collection = database.get_collection.return_value
    collection.find_one.side_effect = [{"_id": "fixture"}, {"_id": "fixture", "createTime": None}]
    clock = Mock(return_value=CREATED)
    journal = MongoExceptionJournal(lambda: database, clock)
    assert journal.find_by_id("fixture")["createTime"] == CREATED
    assert journal.find_by_id("fixture")["createTime"] is None
    clock.assert_called_once_with()
    database.get_collection.assert_called_with("exceptionLog", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))


def test_actual_mongo_round_trip_and_hex_id_does_not_fall_back_to_string(isolated_database):
    database = isolated_database
    journal = MongoExceptionJournal(lambda: database, lambda: CREATED)
    journal.save(ExceptionEntry(CREATED, None, "fixture trace", 31, "fixture error"))
    row = database.exceptionLog.find_one()
    identifier = row.pop("_id")
    assert isinstance(identifier, ObjectId)
    assert row == {"createTime": CREATED.replace(tzinfo=None), "exceptionStackTrace": "fixture trace",
                   "systemErrorCode": 31, "systemErrorMessage": "fixture error"}
    assert type(row["systemErrorCode"]) is int
    database.exceptionLog.insert_many([
        {"_id": HEX, "createTime": CREATED},
        {"_id": "fixture-string", "createTime": CREATED, "exceptionMessage": "fixture generic error"},
    ])
    assert journal.find_by_id(HEX) is None
    assert journal.find_by_id("fixture-string")["exceptionMessage"] == "fixture generic error"
    assert journal.find_by_id(str(identifier))["createTime"] == CREATED
