"""Storage contract for the legacy shareLink collection."""

from typing import Protocol


class ShareConflict(Exception):
    """Either the candidate code or the user/video pair already exists."""


class ShareStore(Protocol):
    def video_exists(self, video_id: str) -> bool: ...
    def for_creator(self, video_id: str, user_id: str | None) -> dict | None: ...
    def by_code(self, code: str) -> dict | None: ...
    def insert(self, document: dict) -> dict: ...
