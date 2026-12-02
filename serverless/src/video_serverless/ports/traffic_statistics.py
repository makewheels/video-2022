from datetime import datetime
from typing import Protocol


class TrafficReads(Protocol):
    def video_bytes(self, video_id: str) -> int: ...

    def daily_bytes(self, start: datetime, end: datetime, skip: int, limit: int) -> list[tuple[str, int]]: ...
