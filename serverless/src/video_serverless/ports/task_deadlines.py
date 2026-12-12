"""Persistence for deadline scans and conditional task transitions."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol


class TaskDeadlineStore(Protocol):
    def get(self, task_id: str) -> dict | None: ...

    def due(self, now: datetime, limit: int, *, statuses: tuple[str, ...]) -> Iterable[dict]: ...

    def change(self, observed: dict, fields: dict) -> dict | None:
        """Atomically match the observed lease and apply all fields, or return None."""
        ...
