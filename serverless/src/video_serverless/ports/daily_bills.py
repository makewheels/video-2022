"""Persistence boundary for daily OSS access bills."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Protocol


class DailyBillStore(Protocol):
    def user_ids(self) -> Iterable[str]: ...

    def created_access_fees(
        self, user_id: str, start: datetime, end: datetime
    ) -> Mapping[str, Decimal]:
        """Return persisted fee IDs and prices for CREATED rows in [start, end)."""
        ...

    def create_once(
        self, user_id: str, start: datetime, end: datetime, bill: dict, fee_ids: tuple[str, ...]
    ) -> dict | None:
        """Atomically insert one bill per user, period and fee type and claim its fees.

        Link all supplied CREATED fees by billId and mark them CHARGED in the
        same commit. Return the stored bill, or None if the period already has
        a bill. A stale fee claim must roll back the whole write.
        """
        ...
