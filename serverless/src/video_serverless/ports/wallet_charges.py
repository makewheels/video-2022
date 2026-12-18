"""Persistence boundary for recoverable wallet charges (M069/M070)."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Protocol


class WalletChargeStore(Protocol):
    def bill(self, bill_id: str) -> dict | None:
        """Return {id, userId, amount, billStatus, transactionId} or None."""
        ...

    def wallet_for_user(self, user_id: str, *, create: bool) -> dict | None:
        """Return {id, userId, balance} for the user's wallet, creating it when asked."""
        ...

    def claim(self, bill: dict, wallet_id: str, now: datetime) -> tuple[dict, bool]:
        """Insert the PENDING consumption transaction for the bill.

        Return (transaction, created). A duplicate sourceId returns the existing
        transaction with created=False instead of raising.
        """
        ...

    def marker(self, wallet_id: str, bill_id: str) -> dict | None:
        """Return the applied debit marker {amount, balanceAfter} if present."""
        ...

    def debit(self, wallet_id: str, bill_id: str, amount: Decimal, now: datetime) -> dict:
        """Atomically subtract the amount and record the marker; return the marker.

        Repeating with an existing marker must not subtract again.
        """
        ...

    def finalize(self, transaction: dict, bill: dict, marker: dict, now: datetime) -> None:
        """Idempotently mark the transaction PAID, link the bill and clear the marker."""
        ...

    def pending(self) -> Sequence[dict]:
        """Return PENDING consumption transactions with id/userId/walletId/amount/sourceId."""
        ...

    def unlinked_paid(self) -> Sequence[dict]:
        """Return PAID consumption transactions whose bill is not CHARGED yet."""
        ...

    def clear_stale_markers(self) -> int:
        """Remove markers whose transaction is already PAID; return how many were cleared."""
        ...