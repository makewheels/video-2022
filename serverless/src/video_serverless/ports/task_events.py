"""Capabilities used during a single task wakeup invocation."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol


class EventQueue(Protocol):
    def consume(self, task_id: str, attempt_id: str, delivery_count: int, *,
                observed_deadline: datetime) -> bool | None:
        """Return true only after recording completion for this delivery."""
        ...

    def recover_task(self, observed: dict) -> bool: ...


class TaskStore(Protocol):
    def get(self, task_id: str) -> dict | None: ...


class InboxStore(Protocol):
    def pending(self, now: datetime, batch_size: int) -> Iterable[dict]: ...
    def due(self, now: datetime, batch_size: int) -> Iterable[dict]: ...
