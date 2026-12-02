import json
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_serverless.business.access_fees import calculate_access_fee

_SAMPLES = Path(__file__).resolve().parents[1] / "contracts/finance/cases.json"
_CONTRACT = json.loads(_SAMPLES.read_text())
_ZONE = ZoneInfo(_CONTRACT["timezone"])
_LOGS = _CONTRACT["fileAccessLogs"]


@pytest.mark.parametrize("case", _LOGS, ids=[case["input"]["id"] for case in _LOGS])
def test_access_fee_matches_contract(case):
    actual = calculate_access_fee(case["input"], _ZONE)
    for field in ("unitPrice", "amount", "feePrice"):
        assert isinstance(actual[field], Decimal)
        actual[field] = format(actual[field], "f")
    assert actual == {**case["expected"], "unitName": "GB"}


@pytest.mark.parametrize("size", [-(2**63), 2**63 - 1])
def test_long_size_and_duration(size):
    row = {"size": size, "createTime": datetime.fromisoformat("2026-03-02T08:00:00+08:00")}
    expected = Decimal(f"{abs(size) * 46566128731}e-20")
    with localcontext(prec=5):
        fee = calculate_access_fee(row, _ZONE)
        assert fee == calculate_access_fee({**row, "duration": 2**63 - 1}, _ZONE)
    assert fee["feePrice"].as_tuple() == expected.as_tuple()
    assert fee["amount"] == size
    assert fee["userId"] is None


@pytest.mark.parametrize("size", [None, True, 1.5, "1", -(2**63) - 1, 2**63])
def test_invalid_size(size):
    with pytest.raises(ValueError, match="size"):
        calculate_access_fee({"size": size, "createTime": "2026-03-02T00:00:00Z"}, _ZONE)


@pytest.mark.parametrize("row", [
    {"createTime": "2026-03-02T00:00:00Z"},
    {"size": 0},
    {"size": 0, "createTime": None},
    {"size": 0, "createTime": "invalid"},
    {"size": 0, "createTime": "2026-03-02T00:00:00"},
])
def test_missing_or_invalid_calculation_fields(row):
    with pytest.raises(ValueError):
        calculate_access_fee(row, _ZONE)
