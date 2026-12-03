"""Access to legacy video entities with an atomic uploader condition on writes."""

from typing import Protocol


class VideoAdminStore(Protocol):
    def find(self, video_id: str) -> dict | None: ...

    def transcodes(self, video_id: str) -> tuple[dict, ...]: ...

    def update_owned(self, video_id: str, uploader_id: str, fields: dict) -> dict | None: ...
