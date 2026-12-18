"""M072: access fees -> daily bill -> wallet debit in an isolated Mongo database."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from bson.decimal128 import Decimal128
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_daily_bills import MongoDailyBills
from video_serverless.adapters.mongo_wallet_charges import MongoWalletCharges
from video_serverless.business.daily_bills import billing_period, generate_daily_bills
from video_serverless.business.wallet_charges import WalletCharges

ZONE = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 3, 2, 12, 0, tzinfo=ZONE)
INSIDE = datetime(2026, 3, 1, 10, 0, tzinfo=ZONE)


@pytest.fixture
def mongo(isolated_database):
    for name in ("ossAccessFee", "bill", "wallet", "transaction"):
        isolated_database.drop_collection(name)
    bills = MongoDailyBills(lambda: isolated_database)
    bills.ensure_indexes()
    charges = MongoWalletCharges(lambda: isolated_database)
    charges.ensure_indexes()
    return isolated_database, bills, charges


def seed(database):
    for fee_id, user_id, price in (("fee-a1", "user-a", "1.234567"), ("fee-a2", "user-a", "0.500000"),
                                   ("fee-b1", "user-b", "2.00"), ("fee-late", "user-a", "9.00")):
        database.ossAccessFee.insert_one({
            "_id": fee_id, "accessId": fee_id, "userId": user_id, "videoId": "video",
            "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件", "feeStatus": "CREATED",
            "feePrice": Decimal128(Decimal(price)), "billId": None,
            "billTime": INSIDE if fee_id != "fee-late" else datetime(2026, 3, 2, 10, 0, tzinfo=ZONE),
            "createTime": INSIDE, "updateTime": INSIDE,
        })
    for user_id, balance in (("user-a", "10.00"), ("user-b", "10.00")):
        database.wallet.insert_one({
            "userId": user_id, "balance": Decimal128(Decimal(balance)),
            "createTime": NOW, "updateTime": NOW,
        })


def test_daily_bill_charge_and_replay(mongo):
    database, bills, charges = mongo
    seed(database)
    start, end = billing_period("prod", NOW, ZONE)
    generated = generate_daily_bills(bills, "prod", NOW, ZONE)
    assert [(bill["userId"], bill["feeCount"], str(bill["realChargePrice"])) for bill in generated] == [
        ("user-a", 2, "1.73"), ("user-b", 1, "2.00")]
    assert {str(row["_id"]): row["billId"] for row in database.ossAccessFee.find()} == {
        "fee-a1": generated[0]["id"], "fee-a2": generated[0]["id"], "fee-b1": generated[1]["id"],
        "fee-late": None,
    }

    runner = WalletCharges(charges, clock=lambda: NOW)
    assert runner.charge(tuple(bill["id"] for bill in generated)) == (
        (generated[0]["id"], "charged"), (generated[1]["id"], "charged"))
    assert {row["userId"]: row["balance"] for row in database.wallet.find()} == {
        "user-a": Decimal128(Decimal("8.27")), "user-b": Decimal128(Decimal("8.00"))}
    rows = list(database.transaction.find({"transactionType": "CONSUMPTION"}).sort("sourceId", 1))
    assert [(row["sourceId"], row["transactionStatus"], row["amount"], row["balance"]) for row in rows] == [
        (generated[0]["id"], "PAID", Decimal128(Decimal("1.73")), Decimal128(Decimal("8.27"))),
        (generated[1]["id"], "PAID", Decimal128(Decimal("2.00")), Decimal128(Decimal("8.00"))),
    ]
    for bill in database.bill.find():
        assert bill["billStatus"] == "CHARGED"

    assert generate_daily_bills(bills, "prod", NOW, ZONE) == []
    assert runner.charge(tuple(bill["id"] for bill in generated)) == (
        (generated[0]["id"], "already-charged"), (generated[1]["id"], "already-charged"))
    assert {row["userId"]: row["balance"] for row in database.wallet.find()} == {
        "user-a": Decimal128(Decimal("8.27")), "user-b": Decimal128(Decimal("8.00"))}


def test_stale_fee_claim_rolls_back_the_bill(mongo):
    database, bills, _ = mongo
    seed(database)
    start, end = billing_period("prod", NOW, ZONE)
    bill = {"userId": "user-a", "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件",
            "billStatus": "CREATED", "chargeTime": NOW, "feeCount": 3,
            "originChargePrice": Decimal("1.73"), "roundDownPrice": Decimal("0.004567"),
            "realChargePrice": Decimal("1.73")}
    assert bills.create_once("user-a", start, end, bill, ("fee-a1", "fee-a2", "missing")) is None
    assert database.bill.count_documents({}) == 0
    assert {row["_id"]: row["feeStatus"] for row in database.ossAccessFee.find()} == {
        "fee-a1": "CREATED", "fee-a2": "CREATED", "fee-b1": "CREATED", "fee-late": "CREATED"}