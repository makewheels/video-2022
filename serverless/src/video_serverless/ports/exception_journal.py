"""Legacy exception-log values; framework and database exceptions stay outside business."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, TypedDict


@dataclass(frozen=True)
class ExceptionEntry:
    created_at: datetime
    exception_message: str | None = field(repr=False)
    stack_trace: str = field(repr=False)
    system_error_code: int | None = None
    system_error_message: str | None = None


class ExceptionJournal(Protocol):
    def save(self, entry: ExceptionEntry) -> None: ...


class ExceptionLog(TypedDict):
    id: str
    systemErrorCode: int | None
    systemErrorMessage: str | None
    exceptionMessage: str | None
    exceptionStackTrace: str | None
    createTime: datetime | None


class ExceptionLookup(Protocol):
    def find_by_id(self, identifier: str) -> ExceptionLog | None: ...
