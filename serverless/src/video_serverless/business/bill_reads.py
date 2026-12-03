from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from video_serverless.ports.bill_reads import BillReads

MAX_PAGE_SIZE = 100
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Bills:
    reads: BillReads

    def page(self, user_id: str, start_ms: int | None, end_ms: int | None, page: int, page_size: int) -> dict:
        if page < 0 or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("Invalid bill page")
        try:
            start = None if start_ms is None else _EPOCH + timedelta(milliseconds=start_ms)
            end = None if end_ms is None else _EPOCH + timedelta(milliseconds=end_ms)
        except OverflowError as error:
            raise ValueError("Bill time is outside the supported range") from error
        if start is not None and end is not None:
            if start > end:
                raise ValueError("Invalid bill time range")
            if start == end:
                return {"list": [], "total": 0}
        rows, total = self.reads.page(user_id, start, end, page * page_size, page_size)
        return {"list": rows, "total": total}

    def detail(self, user_id: str, bill_id: str) -> dict | None:
        return self.reads.find(user_id, bill_id)
