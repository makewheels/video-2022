"""Cross-check the static finance contract without installing a billing path."""
import json
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_DOWN
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest


DATA = json.loads((Path(__file__).parents[1] / "contracts/finance/cases.json").read_text())


def local(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZoneInfo(DATA["timezone"]))


def rounded(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_DOWN)


def check_total(prices, expected):
    origin = abs(rounded(sum(map(Decimal, prices)), 20))
    difference = abs(rounded(origin, 2) - origin)
    assert expected["originChargePrice"] == format(origin, "f")
    assert expected["roundDownPrice"] == format(difference, "f")
    assert expected["realChargePrice"] == format(rounded(origin - difference, 2), "f")


@pytest.mark.parametrize("row", DATA["fileAccessLogs"], ids=lambda r: r["input"]["id"])
def test_access_fee(row):
    log = row["input"]
    moment = local(log["createTime"])
    rate = rounded(Decimal("0.25" if moment.hour < 8 else "0.50") / 1024**3, 20)
    assert row["expected"] == {
        "accessId": log["id"], "userId": log["userId"], "videoId": log["videoId"],
        "fileId": log["fileId"], "billTime": log["createTime"],
        "localDate": moment.date().isoformat(), "amount": str(log["size"]),
        "unitPrice": format(rate, "f"), "feePrice": format(abs(rounded(rate * log["size"], 20)), "f"),
    }


@pytest.mark.parametrize("run", DATA["runs"], ids=lambda r: r["profile"])
def test_profile_window_and_bill_members(run):
    midnight = local(DATA["queryTime"]).replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight if run["profile"] == "dev" else midnight - timedelta(days=1)
    end = start + timedelta(days=1)
    assert (local(run["start"]), local(run["end"])) == (start, end)
    bills = {bill["userId"]: bill for bill in run["expectedBills"]}
    for user in DATA["users"]:
        fees = [row["expected"] for row in DATA["fileAccessLogs"]
                if row["input"]["userId"] == user and row["feeStatusAtQuery"] == "CREATED"
                and start <= local(row["input"]["createTime"]) < end]
        if fees:
            bill = bills.pop(user)
            assert sorted(bill["accessIds"]) == sorted(fee["accessId"] for fee in fees)
            assert bill["feeCount"] == len(fees)
            check_total([fee["feePrice"] for fee in fees], bill)
        else:
            assert user not in bills
    assert not bills


@pytest.mark.parametrize("case", DATA["persistedFeeCases"])
def test_persisted_fee_rounding(case):
    check_total(case["feePrices"], case)


def test_late_collection():
    case = DATA["backfill"]
    log = next(row["input"] for row in DATA["fileAccessLogs"]
               if row["input"]["id"] == case["replayedFileAccessLogId"])
    original = local(log["createTime"]).date()
    assert original == local(case["ossAccessLog"]["time"]).date() < local(case["collectedAt"]).date()
    assert original.isoformat() == case["expectedOriginalLocalDate"]
    assert case["expectedFeeCountFromCollection"] == 0
