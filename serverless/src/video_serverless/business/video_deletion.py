"""Video ownership and Java-compatible partial deletion behavior."""

from collections.abc import Callable
from dataclasses import dataclass

from video_serverless.business.video_status import VideoStatusError
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.ports.video_deletion import VideoDeletionObjects, VideoDeletionStore

_BEFORE_PROGRESS = (Step.PLAY_ITEMS, Step.PLAYLIST_REFERENCES, Step.WATCH_LOGS)
_AFTER_PROGRESS = (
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
        for key in keys:
            if key is None or key in attempted:
                continue
            attempted.add(key)
            try:
                if self.objects.exists(key):
                    self.objects.delete(key)
            except Exception:
                self.warn_object(video_id, step, key)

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
            snapshot = self.store.snapshot(video_id, video)
            for step in _BEFORE_PROGRESS:
                self.store.apply(step, snapshot)

            # Java groups both writes in one try block. A heartbeat failure skips progress.
            try:
                for step in (Step.HEARTBEATS, Step.PROGRESS):
                    self.store.apply(step, snapshot)
            except Exception:
                self.warn(step)

            attempted: set[str] = set()
            for step in _AFTER_PROGRESS:
                if step is Step.TRANSCODE_OBJECTS:
                    self._delete_objects(video_id, step, snapshot.transcode_keys, attempted)
                elif step is Step.TASK_OBJECTS:
                    self._delete_objects(video_id, step, snapshot.task_keys, attempted)
                elif step is Step.COVER_OBJECT:
                    self._delete_objects(video_id, step, (snapshot.cover_key,), attempted)
                elif step is Step.RAW_OBJECT:
                    snapshot = self.store.refresh_raw_references(snapshot)
                    self._delete_objects(video_id, step, (snapshot.raw_object_key,), attempted)
                else:
                    self.store.apply(step, snapshot)
        except Exception:
            raise VideoDeletionFailed(step) from None
