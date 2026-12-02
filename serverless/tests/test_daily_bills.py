import json
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_serverless.business.daily_bills import billing_period, generate_daily_bills

CASES = json.loads((Path(__file__).resolve().parents[1] / "contracts/finance/cases.json").read_text())
ZONE = ZoneInfo(CASES["timezone"])
NOW = datetime.fromisoformat(CASES["queryTime"])


class Store:
    def __init__(self):
        self.fees = {}
        self.bills = {}

    def user_ids(self):
        return CASES["users"]

    def created_access_fees(self, user_id, start, end):
        return {key: row["price"] for key, row in self.fees.items()
                if row["user"] == user_id and row["status"] == "CREATED" and start <= row["time"] < end}

    def create_once(self, user_id, start, end, bill, fee_ids):
        key = (user_id, start, end, bill["feeType"])
        if key in self.bills:
            return None
        stored = {**bill, "id": str(len(self.bills))}
        self.bills[key] = stored
        for fee_id in fee_ids:
            self.fees[fee_id].update(status="CHARGED", billId=stored["id"])
        return stored


@pytest.mark.parametrize("run", CASES["runs"])
def test_period_bills_and_replay(run):
    store = Store()
    for case in CASES["fileAccessLogs"]:
        fee = case["expected"]
        store.fees[fee["accessId"]] = dict(user=fee["userId"], price=Decimal(fee["feePrice"]),
                                           time=datetime.fromisoformat(fee["billTime"]),
                                           status=case["feeStatusAtQuery"])
    period = billing_period(run["profile"], NOW, ZONE)
    assert [v.isoformat() for v in period] == [run["start"], run["end"]]
    bills = generate_daily_bills(store, run["profile"], NOW, ZONE)
    assert len(bills) == len(run["expectedBills"])
    for bill, expected in zip(bills, run["expectedBills"]):
        linked = [k for k, v in store.fees.items() if v.get("billId") == bill["id"]]
        assert linked == expected["accessIds"]
        assert bill == {
            **{k: expected[k] for k in ("userId", "feeCount")},
            **{k: Decimal(expected[k]) for k in ("originChargePrice", "roundDownPrice", "realChargePrice")},
            "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件", "billStatus": "CREATED",
            "id": bill["id"], "chargeTime": NOW,
        }
    assert generate_daily_bills(store, run["profile"], NOW, ZONE) == []
    store.fees["late-arrival"] = dict(user="a", price=Decimal(1), time=period[0], status="CREATED")
    assert generate_daily_bills(store, run["profile"], NOW, ZONE) == []
    assert len(store.bills) == len(bills)


@pytest.mark.parametrize("case", CASES["persistedFeeCases"])
def test_persisted_fee_rounding(case):
    store = Store()
    for i, price in enumerate(case["feePrices"]):
        store.fees[str(i)] = dict(user="a", price=Decimal(price), time=NOW, status="CREATED")
    with localcontext(prec=3):
        bill, = generate_daily_bills(store, "dev", NOW, ZONE)
    for field in ("originChargePrice", "roundDownPrice", "realChargePrice"):
        assert format(bill[field], "f") == case[field]


def test_other_profiles_follow_prod():
    assert billing_period("staging", NOW, ZONE) == billing_period("prod", NOW, ZONE)
