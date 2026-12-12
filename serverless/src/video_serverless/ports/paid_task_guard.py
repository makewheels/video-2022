"""Persistence and remote acceptance lookup capabilities."""

from typing import Protocol


class PaidTaskStore(Protocol):
    def get(self, task_id: str) -> dict | None: ...

    def change(self, observed: dict, fields: dict) -> dict | None:
        """Match task, attempt, lease and paid revision, then apply fields atomically."""
        ...


class PaidTaskLookup(Protocol):
    def __call__(self, provider: str, task_id: str, attempt_id: str) -> bool | None:
        """True for an existing attempt, False for confirmed absence, None if inconclusive."""
        ...
