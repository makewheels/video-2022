"""Recoverable wallet charging: intent, atomic debit marker and idempotent finalize."""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from video_serverless.ports.wallet_charges import WalletChargeStore


class WalletChargeError(RuntimeError):
    pass


@dataclass(frozen=True)
class WalletCharges:
    store: WalletChargeStore
    clock: Callable[[], datetime]

    def charge(self, bill_ids: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        outcomes = tuple((bill_id, self._charge_one(bill_id)) for bill_id in bill_ids)
        self.store.clear_stale_markers()
        return outcomes

    def _charge_one(self, bill_id: str) -> str:
        bill = self.store.bill(bill_id)
        if bill is None:
            return "missing"
        if bill.get("billStatus") == "CHARGED":
            return "already-charged"
        amount = bill.get("amount")
        if amount is None:
            raise WalletChargeError("账单金额缺失")
        wallet = self.store.wallet_for_user(bill["userId"], create=True)
        if wallet is None:
            raise WalletChargeError("钱包不存在")
        transaction, _ = self.store.claim(bill, wallet["id"], self.clock())
        if transaction.get("transactionStatus") == "PAID":
            marker = self.store.marker(wallet["id"], bill_id) or {
                "amount": amount, "balanceAfter": transaction.get("balance")}
            self.store.finalize(transaction, bill, marker, self.clock())
            return "already-paid"
        marker = self.store.marker(wallet["id"], bill_id)
        if marker is None:
            marker = self.store.debit(wallet["id"], bill_id, amount, self.clock())
        self.store.finalize(transaction, bill, marker, self.clock())
        return "charged"

    def recover(self) -> int:
        recovered = 0
        seen: set[str] = set()
        for transaction in self.store.pending():
            bill_id = transaction.get("sourceId")
            if not bill_id or bill_id in seen:
                continue
            seen.add(bill_id)
            if self._resume(transaction):
                recovered += 1
        for transaction in self.store.unlinked_paid():
            bill_id = transaction.get("sourceId")
            if not bill_id or bill_id in seen:
                continue
            seen.add(bill_id)
            bill = self.store.bill(bill_id)
            if bill is None:
                continue
            marker = self.store.marker(transaction["walletId"], bill_id) or {
                "amount": transaction.get("amount"), "balanceAfter": transaction.get("balance")}
            self.store.finalize(transaction, bill, marker, self.clock())
            recovered += 1
        self.store.clear_stale_markers()
        return recovered

    def _resume(self, transaction: dict) -> bool:
        bill_id = transaction["sourceId"]
        bill = self.store.bill(bill_id)
        if bill is None:
            return False
        marker = self.store.marker(transaction["walletId"], bill_id)
        if marker is None:
            marker = self.store.debit(
                transaction["walletId"], bill_id, transaction["amount"], self.clock())
        self.store.finalize(transaction, bill, marker, self.clock())
        return True