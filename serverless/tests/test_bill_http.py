from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from bson import Decimal128, ObjectId
from starlette.testclient import TestClient
from test_daily_bills import Store
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_request_journal import MongoRequestJournal
from video_serverless.adapters.mongo_users import MongoUserReads
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.bill_application import BILL_DETAIL, BILL_LIST
from video_serverless.business.access_fees import calculate_access_fee
from video_serverless.business.bill_reads import Bills
from video_serverless.business.daily_bills import billing_period, generate_daily_bills
from video_serverless.ports.bill_reads import BILL_AMOUNTS
from video_serverless.traffic_statistics_application import DAILY

ZONE = ZoneInfo("Asia/Shanghai")
MIDNIGHT = datetime(2026, 3, 1, tzinfo=UTC)
TOKEN = {"token": "fixture-owner-token"}


def _client(provider, enabled=True):
    backend = build_backend_application(provider, None, profile="prod", local_clock=lambda: MIDNIGHT,
                                        display_timezone=ZONE, worker=1, datacenter=1, traffic_statistics=enabled)
    return TestClient(create_user_asgi(backend))


def _ms(value):
    return value // timedelta(milliseconds=1)


def _range(start, end):
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return {"startTime": _ms(start - epoch), "endTime": _ms(end - epoch)}


def test_bill_route_registration_and_login_before_binding():
    def unused():
        pytest.fail("unexpected database access")

    with _client(unused, enabled=False) as client:
        for path in (BILL_LIST, BILL_DETAIL, DAILY):
            assert client.get(path).status_code == 404
    with _client(unused) as client:
        for path in (BILL_LIST, BILL_DETAIL):
            assert client.get(path, params={"page": "bad"}).status_code == 401
            assert client.options(path).status_code == 401


def test_bill_read_requires_identity_from_first_lookup(monkeypatch):
    resolve = Mock(side_effect=[None, Mock(id="a")])
    monkeypatch.setattr(MongoUserReads, "find_by_token", resolve)
    monkeypatch.setattr(MongoRequestJournal, "save", Mock())
    with _client(lambda: pytest.fail("unexpected bill database access")) as client:
        assert client.get(BILL_LIST, headers=TOKEN).status_code == 401
    assert resolve.call_count == 2


@pytest.mark.parametrize("start,end,page,size",
                         [(0, 1, -1, 1), (0, 1, 0, 0), (0, 1, 0, 101), (1, 0, 0, 1),
                          (None, 2**63 - 1, 0, 1), (-2**63, None, 0, 1)])
def test_invalid_bill_bounds_do_not_query(start, end, page, size):
    reads = Mock()
    with pytest.raises(ValueError):
        Bills(reads).page("a", start, end, page, size)
    reads.page.assert_not_called()


def test_empty_bill_interval_does_not_query():
    reads = Mock()
    assert Bills(reads).page("a", 0, 0, 0, 1) == {"list": [], "total": 0}
    reads.page.assert_not_called()


@pytest.fixture
def finance_db(isolated_database):
    db = isolated_database
    for collection in (db.user, db.bill, db.fileAccessLog):
        collection.delete_many({})
    db.user.insert_many([{"_id": "a", "token": TOKEN["token"]}, {"_id": "b", "token": "fixture-other-token"}])
    return db


def test_bill_fields_and_owner_scoped_pagination(finance_db):
    collection = finance_db.bill
    document = {
        "_id": ObjectId("000000000000000000000002"), "userId": "a", "chargeTime": MIDNIGHT,
        "createTime": MIDNIGHT, "updateTime": MIDNIGHT + timedelta(milliseconds=123),
        "originChargePrice": Decimal128("0.00600000000000000000"), "roundDownPrice": "0.00400000000000000000",
        "realChargePrice": Decimal128("0.00"), "feeCount": 1, "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件",
        "billStatus": "CREATED", "walletId": None, "transactionId": "tx-test", "internalOnly": "hidden",
    }
    last_ms = MIDNIGHT - timedelta(milliseconds=1)
    end = MIDNIGHT + timedelta(days=1)
    collection.insert_many([
        document,
        {"_id": ObjectId("000000000000000000000001"), "userId": "a", "chargeTime": MIDNIGHT},
        {"_id": "older", "userId": "a", "chargeTime": last_ms},
        {"_id": "at-end", "userId": "a", "chargeTime": end},
        {"_id": "foreign", "userId": "b", "chargeTime": MIDNIGHT},
        {"_id": "malformed-owner", "userId": ["a", "b"], "chargeTime": MIDNIGHT},
        {"_id": "unowned", "chargeTime": MIDNIGHT},
    ])
    before = list(collection.find())
    with _client(lambda: finance_db) as client:
        allowed = client.options(BILL_LIST, headers=TOKEN)
        assert allowed.headers["Allow"] == "GET,HEAD,OPTIONS"
        params = {**_range(MIDNIGHT, end), "pageSize": 1, "userId": "b"}

        def list_page(**options):
            return client.get(BILL_LIST, params={**params, **options}, headers=TOKEN).json()["data"]

        expected = {
            "id": str(document["_id"]), "userId": "a", "chargeTime": "2026-03-01T00:00:00.000Z",
            "createTime": "2026-03-01T00:00:00.000Z", "updateTime": "2026-03-01T00:00:00.123Z",
            "originChargePrice": "0.00600000000000000000", "roundDownPrice": "0.00400000000000000000",
            "realChargePrice": "0.00", "feeCount": 1, "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件",
            "billStatus": "CREATED", "walletId": None, "transactionId": "tx-test",
        }
        assert list_page() == {"list": [expected], "total": 2}
        assert list_page(page=1)["list"][0]["id"] == "000000000000000000000001"
        assert list_page(page=2) == {"list": [], "total": 2}
        assert list_page(page=2**31 - 1, pageSize=100) == {"list": [], "total": 2}
        assert list_page(**_range(end, end + timedelta(days=1)))["list"][0]["id"] == "at-end"
        assert list_page(**_range(end + timedelta(days=1), end + timedelta(days=2))) == {"list": [], "total": 0}
        assert client.get(BILL_LIST, headers=TOKEN).json()["data"]["total"] == 4
        assert [bill["id"] for bill in client.get(
            BILL_LIST, params={"endTime": params["startTime"]}, headers=TOKEN).json()["data"]["list"]] == ["older"]
        assert client.get(BILL_DETAIL, params={"billId": expected["id"]}, headers=TOKEN).json()["data"] == expected
        denied = [client.get(BILL_DETAIL, params={"billId": bill_id, "userId": "b"}, headers=TOKEN)
                  for bill_id in ("foreign", "missing", "malformed-owner", "unowned")]
        assert all(response.status_code == 404 and response.json() == denied[0].json() for response in denied)
        assert client.get(BILL_LIST, headers={"token": "invalid"}).status_code == 401
        for bad in ({"page": 2**31}, {"pageSize": -1}, {"startTime": ""}):
            assert client.get(BILL_LIST, params=bad, headers=TOKEN).json()["code"] != 0
    assert list(collection.find()) == before


def test_month_boundary_replays_report_and_reads_generated_bill(finance_db):
    now = datetime(2026, 3, 2, tzinfo=ZONE)
    start, end = billing_period("prod", now, ZONE)
    assert start == datetime(2026, 2, 28, 16, tzinfo=UTC)
    assert end == datetime(2026, 3, 1, 16, tzinfo=UTC)
    before_start = start - timedelta(milliseconds=1)
    events = [(before_start, 5), (start, 0), (MIDNIGHT, 1024**3), (end, 9)]
    store = Store()
    logs = []
    for index, (instant, size) in enumerate(events):
        access_id = str(index)
        row = {"id": access_id, "userId": "a", "videoId": "a-video", "size": size, "createTime": instant}
        logs.append({"_id": access_id, **row})
        fee = calculate_access_fee(row, ZONE)
        store.fees[access_id] = dict(user=fee["userId"], price=fee["feePrice"], time=fee["billTime"], status="CREATED")
    finance_db.fileAccessLog.insert_many(logs)
    before_logs = list(finance_db.fileAccessLog.find())
    bill, = generate_daily_bills(store, "prod", now, ZONE)
    assert [fee_id for fee_id, fee in store.fees.items() if fee.get("billId") == bill["id"]] == ["1", "2"]
    assert generate_daily_bills(store, "prod", now, ZONE) == []
    bill_id = bill.pop("id")
    finance_db.bill.insert_one({"_id": bill_id, **bill,
                                **{field: Decimal128(bill[field]) for field in BILL_AMOUNTS}})
    before_bills = list(finance_db.bill.find())
    with _client(lambda: finance_db) as client:
        report = client.get(DAILY, params=_range(start, end)).json()["data"]
        assert client.get(DAILY, params=_range(start, end)).json()["data"] == report
        assert report["xAxis"]["data"] == ["2026-02-28", "2026-03-01"]
        assert report["series"]["data"] == [0, 1024**3 + 9]
        assert client.get(DAILY, params=_range(end, end)).json()["data"]["series"]["data"] == [9]
        for _ in range(2):
            empty = client.get(DAILY, params=_range(end + timedelta(days=1), end + timedelta(days=2))).json()["data"]
            assert all(empty[key]["data"] == [] for key in ("xAxis", "yAxis", "series"))
            assert client.get(BILL_LIST, params=_range(start, end), headers=TOKEN).json()["data"]["total"] == 0
        data = client.get(BILL_LIST, params=_range(end, end + timedelta(days=1)), headers=TOKEN).json()["data"]
        charged, = data["list"]
        assert charged["id"] == bill_id
        assert charged["feeCount"] == 2
        assert charged["originChargePrice"] == "0.50000000000242745344"
        assert charged["roundDownPrice"] == "0.00000000000242745344"
        assert charged["realChargePrice"] == "0.50"
    assert list(finance_db.bill.find()) == before_bills
    assert list(finance_db.fileAccessLog.find()) == before_logs
