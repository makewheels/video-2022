"""M068: reproduce the Java finance write sequence with synthetic records."""

from decimal import Decimal

import pytest


@pytest.mark.parametrize(("stop_after", "balance", "transactions", "link", "status"), [
    pytest.param(
        None, "7.50", True, "tx-1", "CHARGED", id="complete",
    ),
    pytest.param(
        "wallet", "7.50", False, None, "CREATED", id="debit-without-transaction",
    ),
    pytest.param(
        "transaction", "7.50", True, None, "CREATED", id="transaction-without-bill-link",
    ),
    pytest.param(
        "bill_link", "7.50", True, "tx-1", "CREATED", id="bill-link-without-status",
    ),
])
def test_legacy_wallet_write_gaps(stop_after, balance, transactions, link, status):
    ledger = LegacyLedger()
    if stop_after is None:
        ledger.charge(bill_ids=("bill-a",))
    else:
        with pytest.raises(InterruptedWrite, match=stop_after):
            ledger.charge(bill_ids=("bill-a",), stop_after=stop_after)

    assert ledger.balances == {"user-a": Decimal(balance), "user-b": Decimal("20.00")}
    assert ledger.transactions == ({"tx-1": {
        "userId": "user-a",
        "walletId": "wallet-a",
        "amount": Decimal("2.50"),
        "balance": Decimal("7.50"),
        "transactionType": "CONSUMPTION",
        "transactionFlow": "EXPENSE",
        "transactionStatus": "PAID",
        "sourceId": "bill-a",
    }} if transactions else {})
    bill = ledger.bills["bill-a"]
    assert (bill["transactionId"], bill["billStatus"], bill["walletId"]) == (link, status, None)


@pytest.mark.parametrize(("stop_after", "original_balances"), [
    ("wallet", []),
    ("transaction", [Decimal("7.50")]),
    ("bill_link", [Decimal("7.50")]),
    (None, [Decimal("7.50")]),
])
def test_replaying_the_same_bill_debits_again(stop_after, original_balances):
    ledger = LegacyLedger()
    if stop_after is None:
        ledger.charge(bill_ids=("bill-a",))
    else:
        with pytest.raises(InterruptedWrite, match=stop_after):
            ledger.charge(bill_ids=("bill-a",), stop_after=stop_after)

    ledger.charge(bill_ids=("bill-a",))

    assert ledger.balances["user-a"] == Decimal("5.00")
    assert [row["balance"] for row in ledger.transactions.values()] == [*original_balances, Decimal("5.00")]
    assert {row["sourceId"] for row in ledger.transactions.values()} == {"bill-a"}
    assert ledger.bills["bill-a"]["transactionId"] == f"tx-{len(original_balances) + 1}"
    assert ledger.bills["bill-a"]["billStatus"] == "CHARGED"


def test_first_transaction_marks_the_whole_batch_charged():
    ledger = LegacyLedger()
    with pytest.raises(InterruptedWrite, match="bill_status"):
        ledger.charge(bill_ids=("bill-a", "bill-b"), stop_after="bill_status")

    assert ledger.balances == {"user-a": Decimal("7.50"), "user-b": Decimal("20.00")}
    assert [row["sourceId"] for row in ledger.transactions.values()] == ["bill-a"]
    assert [(bill["transactionId"], bill["billStatus"]) for bill in ledger.bills.values()] == [
        ("tx-1", "CHARGED"), ("tx-1", "CHARGED"),
    ]


def test_completed_batch_links_every_bill_to_the_last_transaction():
    ledger = LegacyLedger()
    ledger.charge(bill_ids=("bill-a", "bill-b"))

    assert ledger.balances == {"user-a": Decimal("7.50"), "user-b": Decimal("16.00")}
    assert {key: row["sourceId"] for key, row in ledger.transactions.items()} == {
        "tx-1": "bill-a", "tx-2": "bill-b",
    }
    assert [bill["transactionId"] for bill in ledger.bills.values()] == ["tx-2", "tx-2"]


class InterruptedWrite(Exception):
    """An interruption after the selected write has taken effect."""


class LegacyLedger:
    """Model TransactionService.createTransaction with existing wallets and bills.

    Assume each write reached storage before simulating an interruption. Use
    a fixed query result order because BillRepository.listByIds has no sort.
    """

    def __init__(self):
        self.balances = {"user-a": Decimal("10.00"), "user-b": Decimal("20.00")}
        self.wallet_ids = {"user-a": "wallet-a", "user-b": "wallet-b"}
        self.bills = {
            "bill-a": self._bill(user_id="user-a", amount="2.50"),
            "bill-b": self._bill(user_id="user-b", amount="4.00"),
        }
        self.transactions = {}

    @staticmethod
    def _bill(*, user_id, amount):
        return {
            "userId": user_id,
            "realChargePrice": Decimal(amount),
            "billStatus": "CREATED",
            "transactionId": None,
            "walletId": None,
        }

    def charge(self, *, bill_ids, stop_after=None):
        def after_write(step):
            if step == stop_after:
                raise InterruptedWrite(step)

        batch = {bill_id: bill for bill_id, bill in self.bills.items() if bill_id in bill_ids}
        for bill_id, bill in batch.items():
            user_id = bill["userId"]
            amount = bill["realChargePrice"]
            self.balances[user_id] -= amount
            after_write("wallet")

            transaction_id = f"tx-{len(self.transactions) + 1}"
            self.transactions[transaction_id] = {
                "userId": user_id,
                "walletId": self.wallet_ids[user_id],
                "amount": amount,
                "balance": self.balances[user_id],
                "transactionType": "CONSUMPTION",
                "transactionFlow": "EXPENSE",
                "transactionStatus": "PAID",
                "sourceId": bill_id,
            }
            after_write("transaction")

            # BillRepository applies each independent update to all input IDs.
            for batch_bill in batch.values():
                batch_bill["transactionId"] = transaction_id
            after_write("bill_link")
            for batch_bill in batch.values():
                batch_bill["billStatus"] = "CHARGED"
            after_write("bill_status")
