"""Video ownership and Java-compatible partial deletion behavior."""

from collections.abc import Callable
from dataclasses import dataclass

from video_serverless.business.video_status import VideoStatusError
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.ports.video_deletion import DeletionStepResult, VideoDeletionObjects, VideoDeletionStore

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

    def _delete_objects(self, video_id, step, keys, attempted):
        failed_keys = []
        for key in keys:
            if key in attempted:
                continue
            attempted.add(key)
            try:
                if self.objects.exists(key):
                    self.objects.delete(key)
            except Exception:
                failed_keys.append(key)
                self.warn_object(video_id, step, key)
        return tuple(failed_keys)

    def _apply_step(self, step, snapshot, object_keys, attempted, heartbeat_failed):
        if step is Step.PROGRESS and heartbeat_failed:
            return DeletionStepResult(step, "skipped", reason="heartbeat_failed")
        if step is Step.RAW_OBJECT and snapshot.shared_raw_object:
            return DeletionStepResult(step, "skipped", reason="shared_raw_object")
        if step is Step.RAW_FILE and snapshot.shared_raw_record:
            return DeletionStepResult(step, "skipped", reason="shared_raw_record")
        if step in object_keys:
            failed_keys = self._delete_objects(snapshot.video_id, step, object_keys[step], attempted)
            return DeletionStepResult(step, "failed" if failed_keys else "completed", failed_keys)
        self.store.apply(step, snapshot)
        return DeletionStepResult(step, "completed")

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

        step = Step.SNAPSHOT
        try:
            snapshot, attempt_id = self.store.begin(video_id, owner)
            object_keys = snapshot.object_keys()
            attempted: set[str] = set()
            heartbeat_failed = partial = False
            for step in _STEPS:
                self.store.start_step(attempt_id, step)
                try:
                    if step is Step.RAW_OBJECT:
                        snapshot = self.store.refresh_raw_references(snapshot)
                    result = self._apply_step(step, snapshot, object_keys, attempted, heartbeat_failed)
                except Exception:
                    result = DeletionStepResult(step, "failed")
                    if step not in (Step.HEARTBEATS, Step.PROGRESS):
                        self.store.record_step(attempt_id, result, status="failed")
                        raise
                    # Java groups both writes in one try block. A heartbeat failure skips progress.
                    heartbeat_failed = step is Step.HEARTBEATS
                    self.warn(step)
                partial |= result.status == "failed"
                status = ("partial" if partial else "completed") if step is Step.VIDEO else None
                self.store.record_step(attempt_id, result, status=status)
        except Exception:
            raise VideoDeletionFailed(step) from None
