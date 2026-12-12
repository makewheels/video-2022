"""Capabilities used by the daily OSS access log collector."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import ContextManager, Protocol


@dataclass(frozen=True)
class LogPage:
    keys: tuple[str, ...]
    next_token: str | None


class Lister(Protocol):
    def list_page(self, *, prefix: str, token: str | None, page_size: int) -> LogPage: ...


class LogParser(Protocol):
    def open(self, key: str, batch_id: str, file_id: str) -> ContextManager[Iterator[dict]]: ...


# The consumer must durably upsert by (batch ID, object key, record ordinal) before returning.
RowConsumer = Callable[[str, str, int, dict], None]


class BatchStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class BatchProgress:
    date: str
    batch_id: str
    batch_number: int
    input_token: str | None
    update_time: datetime
    next_token: str | None = None
    status: BatchStatus = BatchStatus.PENDING
    attempts: int = 1
    objects_seen: int = 0
    objects_parsed: int = 0
    last_error: str | None = None
    keys: tuple[str, ...] | None = None
    revision: int = 0
    force_reason: str | None = None


class ProgressStore(Protocol):
    def latest(self, date: str) -> BatchProgress | None: ...

    def save(self, batch: BatchProgress) -> bool:
        """Insert revision zero or replace the immediately preceding revision atomically."""
        ...
