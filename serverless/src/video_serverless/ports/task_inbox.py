"""Persistence and durable wakeup boundaries for raw commands."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol


class TaskInbox(Protocol):
    def create(self, document: dict) -> dict | None: ...
    def get(self, task_id: str) -> dict | None: ...
    def change(self, observed: dict, fields: dict) -> dict | None: ...
    def due(self, now: datetime, limit: int | None) -> Iterable[dict]: ...


class TaskDelivery(Protocol):
    def send(self, task_id: str, attempt_id: str, delivery_count: int) -> None:
        """Return only after durable transport acceptance, or raise."""
        ...
