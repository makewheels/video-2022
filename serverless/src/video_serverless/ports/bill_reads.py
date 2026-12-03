from datetime import datetime
from typing import Protocol

BILL_AMOUNTS = ("originChargePrice", "roundDownPrice", "realChargePrice")
BILL_DATES = ("createTime", "updateTime", "chargeTime")
BILL_FIELDS = (*BILL_AMOUNTS, *BILL_DATES, "userId", "walletId", "transactionId", "feeCount",
               "feeType", "feeTypeName", "billStatus")


class BillReads(Protocol):
    def page(
        self, user_id: str, start: datetime | None, end: datetime | None, skip: int, limit: int,
    ) -> tuple[list[dict], int]: ...

    def find(self, user_id: str, bill_id: str) -> dict | None: ...
