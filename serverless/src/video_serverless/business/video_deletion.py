"""Video ownership and Java-compatible partial deletion behavior."""

from collections.abc import Callable
from dataclasses import dataclass

from video_serverless.business.video_status import VideoStatusError
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.ports.video_deletion import VideoDeletionJournal, VideoDeletionObjects, VideoDeletionStore

_STEPS = (
    Step.PLAY_ITEMS, Step.PLAYLIST_REFERENCES, Step.WATCH_LOGS, Step.HEARTBEATS, Step.PROGRESS,
    Step.SEGMENTS, Step.TRANSCODE_OBJECTS, Step.TRANSCODES, Step.TASK_OBJECTS, Step.LEGACY_TASKS, Step.CLOUD_TASKS,
    Step.COVER_OBJECT, Step.COVER_FILE, Step.COVER, Step.RAW_OBJECT, Step.RAW_FILE, Step.COMMENT_LIKES,
    Step.COMMENTS, Step.VIDEO_LIKES, Step.SHARE_LINKS, Step.VIDEO,
)


class VideoDeletionFailed(RuntimeError):
    def __init__(self, step: Step):
        self.step = step
        super().__init__(step.value)


@dataclass(frozen=True)
class VideoDeletion:
    store: VideoDeletionStore
    warn: Callable[[Step], None]
    objects: VideoDeletionObjects
    warn_object: Callable[[str, Step, str], None]
    journal: VideoDeletionJournal

    def _record(self, attempt_id, step, outcome, *, status=None, **details):
        try:
            self.journal.record(attempt_id, {"step": step.value, "outcome": outcome, **details}, status=status)
        except Exception:
            raise VideoDeletionFailed(Step.JOURNAL) from None

    def _delete_objects(self, attempt_id, video_id, step, keys, attempted):
        failed = False
        for key in keys:
            if key in attempted:
                continue
            attempted.add(key)
            operation = "exists"
            try:
                if self.objects.exists(key):
                    operation = "delete"
                    self.objects.delete(key)
            except Exception:
                self._record(attempt_id, step, "OBJECT_FAILED", key=key, operation=operation)
                self.warn_object(video_id, step, key)
                failed = True
        return failed

    def _apply(self, attempt_id, step, snapshot):
        try:
            if step is Step.RAW_OBJECT:
                return self.store.refresh_raw_references(snapshot)
            self.store.apply(step, snapshot)
        except Exception:
            if step in (Step.HEARTBEATS, Step.PROGRESS):
                self._record(attempt_id, step, "FAILED")
                self.warn(step)
                return None
            self._record(attempt_id, step, "FAILED", status="FAILED")
            raise VideoDeletionFailed(step) from None
        return snapshot

    def delete(self, video_id: str, user_id: str | None) -> None:
        try:
            video = self.store.find_video(video_id)
        except Exception:
            raise VideoDeletionFailed(Step.SNAPSHOT) from None
        if video is None:
            raise VideoStatusError(22, f"视频不存在, videoId = {video_id}")
        owner = video.get("uploaderId")
        if user_id is None or user_id != owner:
            raise VideoStatusError(
                23, f"视频不属于user, videoId = {video_id}, ownerId = {owner}, userId = {user_id}")

        try:
            snapshot = self.store.snapshot(video_id, video)
            attempt_id = self.journal.start(snapshot, _STEPS)
        except Exception:
            raise VideoDeletionFailed(Step.SNAPSHOT) from None

        try:
            self.store.fence_callbacks(snapshot)
        except Exception:
            self._record(attempt_id, Step.SNAPSHOT, "FAILED", status="FAILED")
            raise VideoDeletionFailed(Step.SNAPSHOT) from None

        partial = heartbeat_failed = False
        attempted: set[str] = set()
        for step in _STEPS:
            if step is Step.PROGRESS and heartbeat_failed:
                self._record(attempt_id, step, "SKIPPED", reason=Step.HEARTBEATS.value)
                continue
            self._record(attempt_id, step, "STARTED")
            if step is Step.RAW_OBJECT:
                snapshot = self._apply(attempt_id, step, snapshot)
                self._record(attempt_id, step, "REFERENCES_CHECKED",
                             sharedRawRecord=snapshot.shared_raw_record, sharedRawObject=snapshot.shared_raw_object)
            keys = snapshot.object_keys(step)
            if keys is not None:
                failed = self._delete_objects(attempt_id, video_id, step, keys, attempted)
                self._record(attempt_id, step, "PARTIAL" if failed else "COMPLETED")
                partial |= failed
            elif self._apply(attempt_id, step, snapshot) is None:
                # Both writes share Java's catch block. A heartbeat failure skips progress.
                heartbeat_failed = step is Step.HEARTBEATS
                partial = True
            else:
                status = ("PARTIAL" if partial else "SUCCEEDED") if step is Step.VIDEO else None
                self._record(attempt_id, step, "COMPLETED", status=status)
