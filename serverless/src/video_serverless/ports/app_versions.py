"""Platform-specific release metadata storage."""

from typing import Protocol


class AppVersionRepository(Protocol):
    def latest(self, platform: str) -> dict | None: ...

    def insert(self, release: dict) -> str: ...
