"""Storage boundary for the ordered video deletion cascade."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class DeletionStep(StrEnum):
    SNAPSHOT = "snapshot"
    JOURNAL = "journal"
    PLAY_ITEMS = "playItem"
    PLAYLIST_REFERENCES = "playlist.videoList"
    WATCH_LOGS = "watchLog"
    HEARTBEATS = "heartbeat"
    PROGRESS = "progress"
    SEGMENTS = "tsFile"
    TRANSCODE_OBJECTS = "oss.transcode"
    TRANSCODES = "transcode"
    TASK_OBJECTS = "oss.task"
    LEGACY_TASKS = "fcTask"
    CLOUD_TASKS = "cloudTaskInbox"
    COVER_OBJECT = "oss.cover"
    COVER_FILE = "cover.file"
    COVER = "cover"
    RAW_OBJECT = "oss.raw"
    RAW_FILE = "rawFile"
    COMMENT_LIKES = "comment_like"
    COMMENTS = "comment"
    VIDEO_LIKES = "video_like"
    SHARE_LINKS = "shareLink"
    VIDEO = "video"


@dataclass(frozen=True)
class VideoDeletionSnapshot:
    video_id: str
    uploader_id: str
    comment_ids: tuple[str, ...]
    segment_ids: tuple[tuple[str, ...], ...]
    transcode_ids: tuple[str, ...]
    transcode_keys: tuple[str, ...]
    task_keys: tuple[str, ...]
    cover_id: str | None
    cover_file_id: str | None
    cover_key: str | None
    raw_file_id: str | None
    raw_key: str | None
    raw_md5: str | None
    shared_raw_record: bool
    shared_raw_object: bool
    callback_task_ids: tuple[str, ...] = ()
    callback_revision: int | None = None

    @property
    def raw_object_key(self) -> str | None:
        return None if self.shared_raw_object else self.raw_key

    def object_keys(self, step: DeletionStep) -> tuple[str, ...] | None:
        match step:
            case DeletionStep.TRANSCODE_OBJECTS:
                return self.transcode_keys
            case DeletionStep.TASK_OBJECTS:
                return self.task_keys
            case DeletionStep.COVER_OBJECT:
                return () if self.cover_key is None else (self.cover_key,)
            case DeletionStep.RAW_OBJECT:
                key = self.raw_object_key
                return () if key is None else (key,)
        return None


class VideoDeletionStore(Protocol):
    def find_video(self, video_id: str) -> dict | None: ...
    def snapshot(self, video_id: str, video: dict) -> VideoDeletionSnapshot: ...
    def fence_callbacks(self, snapshot: VideoDeletionSnapshot) -> None: ...
    def refresh_raw_references(self, snapshot: VideoDeletionSnapshot) -> VideoDeletionSnapshot: ...
    def apply(self, step: DeletionStep, snapshot: VideoDeletionSnapshot) -> None: ...


class VideoDeletionJournal(Protocol):
    def start(self, snapshot: VideoDeletionSnapshot, steps: tuple[DeletionStep, ...]) -> str: ...
    def record(self, attempt_id: str, event: dict, *, status: str | None = None) -> None: ...


class VideoDeletionObjects(Protocol):
    """Object deletion treats an already missing key as success."""

    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
