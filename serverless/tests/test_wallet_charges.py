"""M069/M070/M071: recoverable wallet charging, crash points and isolated Mongo atomicity."""

from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from bson import ObjectId
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_wallet_charges import MongoWalletCharges
from video_serverless.business.wallet_charges import WalletCharges

NOW = datetime(2024, 1, 15, tzinfo=UTC)


class Crash(RuntimeError):
    pass


class FakeStore:
    """Same protocol as MongoWalletCharges, with an explicit write log for crash points."""

    def __init__(self, *, fail_after=None):
        self.bills = {
            "bill-a": {"id": "bill-a", "userId": "user-a", "amount": Decimal("2.50"),
                       "billStatus": "CREATED", "transactionId": None},
            "bill-b": {"id": "bill-b", "userId": "user-a", "amount": Decimal("4.00"),
                       "billStatus": "CREATED", "transactionId": None},
        }
        self.wallets = {"wallet-a": {"id": "wallet-a", "userId": "user-a", "balance": Decimal("10.00")}}
        self.transactions = {}
        self.markers = {}
        self.writes = []
        self.fail_after = fail_after

    def _write(self, step):
        self.writes.append(step)
        if step == self.fail_after:
            raise Crash(step)

    def bill(self, bill_id):
        bill = self.bills.get(bill_id)
        return deepcopy(bill) if bill is not None else None

    def wallet_for_user(self, user_id, *, create):
        for wallet in self.wallets.values():
            if wallet["userId"] == user_id:
                return dict(wallet)
        return None

    def claim(self, bill, wallet_id, now):
        if bill["id"] in self.transactions:
            return dict(self.transactions[bill["id"]]), False
        transaction = {"id": "tx-" + bill["id"], "userId": bill["userId"], "walletId": wallet_id,
                       "amount": bill["amount"], "transactionStatus": "PENDING",
                       "sourceId": bill["id"], "balance": None}
        self.transactions[bill["id"]] = transaction
        self._write("claim")
        return dict(transaction), True

    def marker(self, wallet_id, bill_id):
        marker = self.markers.get((wallet_id, bill_id))
        return dict(marker) if marker is not None else None

    def debit(self, wallet_id, bill_id, amount, now):
        key = (wallet_id, bill_id)
        if key in self.markers:
            return dict(self.markers[key])
        wallet = self.wallets[wallet_id]
        wallet["balance"] -= amount
        self.markers[key] = {"amount": amount, "balanceAfter": wallet["balance"]}
        self._write("debit")
        return dict(self.markers[key])

    def finalize(self, transaction, bill, marker, now):
        stored = self.transactions[transaction["sourceId"]]
        if stored["transactionStatus"] == "PENDING":
            stored["transactionStatus"] = "PAID"
            stored["balance"] = marker["balanceAfter"]
            self._write("transaction")
        self.bills[bill["id"]]["transactionId"] = transaction["id"]
        self.bills[bill["id"]]["billStatus"] = "CHARGED"
        self._write("bill")
        self.markers.pop((transaction["walletId"], bill["id"]), None)
        self._write("marker")

    def pending(self):
        return tuple(dict(row) for row in self.transactions.values()
                     if row["transactionStatus"] == "PENDING")

    def unlinked_paid(self):
        return tuple(dict(row) for row in self.transactions.values()
                     if row["transactionStatus"] == "PAID"
                     and self.bills[row["sourceId"]]["billStatus"] != "CHARGED")

    def clear_stale_markers(self):
        cleared = 0
        for (wallet_id, bill_id), marker in tuple(self.markers.items()):
            row = self.transactions.get(bill_id)
            if row is not None and row["transactionStatus"] == "PAID":
                del self.markers[(wallet_id, bill_id)]
                cleared += 1
        return cleared


def charges(store, *, fail_after=None):
    store.fail_after = fail_after
    return WalletCharges(store, clock=lambda: NOW)


@pytest.mark.parametrize("crash", [None, "claim", "debit", "transaction", "bill", "marker"])
def test_charge_resumes_at_every_crash_point_without_double_debit(crash):
    store = FakeStore()
    runner = charges(store, fail_after=crash)
    if crash is None:
        assert runner.charge(("bill-a",)) == (("bill-a", "charged"),)
    else:
        with pytest.raises(Crash, match=crash):
            runner.charge(("bill-a",))
        store.fail_after = None
        runner.charge(("bill-a",))

    assert store.wallets["wallet-a"]["balance"] == Decimal("7.50")
    assert store.transactions["bill-a"]["transactionStatus"] == "PAID"
    assert store.transactions["bill-a"]["balance"] == Decimal("7.50")
    assert store.bills["bill-a"]["billStatus"] == "CHARGED"
    assert store.bills["bill-a"]["transactionId"] == "tx-bill-a"
    assert store.markers == {}


def test_replaying_a_charged_bill_does_not_debit_again():
    store = FakeStore()
    runner = charges(store)
    assert runner.charge(("bill-a",)) == (("bill-a", "charged"),)
    assert runner.charge(("bill-a",)) == (("bill-a", "already-charged"),)
    assert store.wallets["wallet-a"]["balance"] == Decimal("7.50")
    assert len(store.transactions) == 1


def test_each_bill_links_to_its_own_transaction():
    store = FakeStore()
    charges(store).charge(("bill-a", "bill-b"))
    assert store.wallets["wallet-a"]["balance"] == Decimal("3.50")
    assert [(row["transactionId"], row["billStatus"]) for row in store.bills.values()] == [
        ("tx-bill-a", "CHARGED"), ("tx-bill-b", "CHARGED")]
    assert [row["balance"] for row in store.transactions.values()] == [
        Decimal("7.50"), Decimal("3.50")]


def test_recover_after_claim_without_debit_applies_exactly_once():
    store = FakeStore()
    runner = charges(store)
    wallet = store.wallets["wallet-a"]
    runner.store.claim(store.bills["bill-a"], wallet["id"], NOW)
    assert runner.recover() == 1
    assert store.wallets["wallet-a"]["balance"] == Decimal("7.50")
    assert store.transactions["bill-a"]["transactionStatus"] == "PAID"


def test_recover_after_paid_transaction_with_unlinked_bill():
    store = FakeStore()
    runner = charges(store)
    wallet = store.wallets["wallet-a"]
    transaction, _ = runner.store.claim(store.bills["bill-a"], wallet["id"], NOW)
    runner.store.debit(wallet["id"], "bill-a", transaction["amount"], NOW)
    store.transactions["bill-a"]["transactionStatus"] = "PAID"
    store.transactions["bill-a"]["balance"] = Decimal("7.50")
    assert store.bills["bill-a"]["billStatus"] == "CREATED"
    assert runner.recover() == 1
    assert store.bills["bill-a"]["billStatus"] == "CHARGED"
    assert store.wallets["wallet-a"]["balance"] == Decimal("7.50")


def test_stale_marker_after_paid_is_cleared():
    store = FakeStore()
    runner = charges(store)
    wallet = store.wallets["wallet-a"]
    transaction, _ = runner.store.claim(store.bills["bill-a"], wallet["id"], NOW)
    runner.store.debit(wallet["id"], "bill-a", transaction["amount"], NOW)
    store.transactions["bill-a"]["transactionStatus"] = "PAID"
    store.bills["bill-a"]["billStatus"] = "CHARGED"
    runner.recover()
    assert store.markers == {}
    assert store.wallets["wallet-a"]["balance"] == Decimal("7.50")


def test_negative_balance_is_preserved():
    store = FakeStore()
    store.wallets["wallet-a"]["balance"] = Decimal("1.00")
    charges(store).charge(("bill-a",))
    assert store.wallets["wallet-a"]["balance"] == Decimal("-1.50")


@pytest.fixture
def mongo(isolated_database):
    for name in ("wallet", "bill", "transaction"):
        isolated_database.drop_collection(name)
    store = MongoWalletCharges(lambda: isolated_database)
    store.ensure_indexes()
    return isolated_database, store


def seed_mongo(database):
    from bson import ObjectId
    from bson.decimal128 import Decimal128

    wallet_id = str(database.wallet.insert_one({
        "userId": "user-a", "balance": Decimal128(Decimal("10.00")),
        "createTime": NOW, "updateTime": NOW}).inserted_id)
    bills = {}
    for name, amount in (("bill-a", "2.50"), ("bill-b", "4.00")):
        bills[name] = str(database.bill.insert_one({
            "_id": ObjectId(), "userId": "user-a", "realChargePrice": Decimal128(Decimal(amount)),
            "billStatus": "CREATED", "transactionId": None,
            "createTime": NOW, "updateTime": NOW}).inserted_id)
    return wallet_id, bills


def test_mongo_charge_is_idempotent_and_links_each_bill(mongo):
    from bson.decimal128 import Decimal128

    database, store = mongo
    _, bills = seed_mongo(database)
    runner = WalletCharges(store, clock=lambda: NOW)
    assert runner.charge((bills["bill-a"], bills["bill-b"])) == (
        (bills["bill-a"], "charged"), (bills["bill-b"], "charged"))
    assert runner.charge((bills["bill-a"],)) == ((bills["bill-a"], "already-charged"),)

    wallet = database.wallet.find_one({"userId": "user-a"})
    assert wallet["balance"] == Decimal128(Decimal("3.50"))
    rows = list(database.transaction.find({"transactionType": "CONSUMPTION"}).sort("sourceId", 1))
    assert [(row["sourceId"], row["transactionStatus"], row["balance"]) for row in rows] == [
        (bills["bill-a"], "PAID", Decimal128(Decimal("7.50"))),
        (bills["bill-b"], "PAID", Decimal128(Decimal("3.50"))),
    ]
    expected = {source: str(transaction_id) for source, transaction_id in
                ((bills["bill-a"], rows[0]["_id"]), (bills["bill-b"], rows[1]["_id"]))}
    for bill_id, transaction_id in expected.items():
        row = database.bill.find_one({"_id": ObjectId(bill_id)})
        assert (row["transactionId"], row["billStatus"]) == (transaction_id, "CHARGED")
    assert wallet.get("pendingCharges") in (None, {})


def test_mongo_debit_marker_is_atomic(mongo):
    from bson.decimal128 import Decimal128

    database, store = mongo
    wallet_id, _ = seed_mongo(database)
    first = store.debit(wallet_id, "bill-a", Decimal("2.50"), NOW)
    second = store.debit(wallet_id, "bill-a", Decimal("2.50"), NOW)
    assert first == second == {"amount": Decimal("2.50"), "balanceAfter": Decimal("7.50")}
    assert database.wallet.find_one({"userId": "user-a"})["balance"] == Decimal128(Decimal("7.50"))
    assert store.marker(wallet_id, "bill-a") == {"amount": Decimal("2.50"), "balanceAfter": Decimal("7.50")}


def test_mongo_recover_resumes_pending_without_and_with_marker(mongo):
    from bson.decimal128 import Decimal128

    database, store = mongo
    wallet_id, bills = seed_mongo(database)
    runner = WalletCharges(store, clock=lambda: NOW)
    bill = store.bill(bills["bill-a"])
    store.claim(bill, wallet_id, NOW)
    assert runner.recover() == 1
    assert database.wallet.find_one({"userId": "user-a"})["balance"] == Decimal128(Decimal("7.50"))
    assert database.transaction.find_one({"sourceId": bills["bill-a"]})["transactionStatus"] == "PAID"
    assert database.bill.find_one({"_id": ObjectId(bills["bill-a"])})["billStatus"] == "CHARGED"

    bill_b = store.bill(bills["bill-b"])
    store.claim(bill_b, wallet_id, NOW)
    store.debit(wallet_id, bills["bill-b"], bill_b["amount"], NOW)
    assert runner.recover() == 1
    assert database.wallet.find_one({"userId": "user-a"})["balance"] == Decimal128(Decimal("3.50"))
    assert store.marker(wallet_id, bills["bill-b"]) is None


def test_mongo_unique_index_rejects_duplicate_consumption_source(mongo):
    from pymongo.errors import DuplicateKeyError

    database, store = mongo
    wallet_id, bills = seed_mongo(database)
    bill = store.bill(bills["bill-a"])
    store.claim(bill, wallet_id, NOW)
    existing, created = store.claim(bill, wallet_id, NOW)
    assert created is False
    assert existing["sourceId"] == bills["bill-a"]
    with pytest.raises(DuplicateKeyError):
        database.transaction.insert_one({"sourceId": bills["bill-a"], "transactionType": "CONSUMPTION",
                                         "transactionStatus": "PAID"})