"""Finish one authorized LOCAL rendition. Invalid output propagates to the caller."""

from dataclasses import dataclass
from typing import Callable

from video_serverless.business.local_covers import LocalCoverError
from video_serverless.business.local_output_registration import LocalOutputRegistration
from video_serverless.business.openapi_webhooks import WebhookEventPublisher
from video_serverless.business.video_readiness import VideoReadiness
from video_serverless.ports.local_transcodes import LocalTranscodeStore


@dataclass(frozen=True)
class LocalTranscodeFinish:
    store: LocalTranscodeStore
    registration: LocalOutputRegistration
    readiness: VideoReadiness
    events: WebhookEventPublisher
    on_ready: Callable[[str], None]

    def finish(self, user_id: str, transcode_id: str) -> None:
        task = self.store.transcode(transcode_id)
        if task is None:
            raise LocalCoverError(22, "转码任务不存在: " + transcode_id)
        if task.get("provider") != "LOCAL_TRANSCODE" or task.get("currentProvider") not in (None, "LOCAL_TRANSCODE"):
            raise LocalCoverError(21, "该转码任务不是本地转码")
        video_id = task["videoId"]
        if not self.store.video_exists(video_id):
            raise LocalCoverError(22, f"视频不存在, videoId = {video_id}")
        if not user_id or not self.store.user_exists(user_id):
            raise LocalCoverError(14, f"用户不存在, userId = {user_id}")
        video = self.store.video(video_id)
        if video is None:
            raise LocalCoverError(22, f"视频不存在, videoId = {video_id}")
        owner = video.get("uploaderId")
        if owner != user_id:
            raise LocalCoverError(23, f"视频不属于user, videoId = {video_id}, ownerId = {owner}, userId = {user_id}")
        if task.get("status") == "FINISHED":
            return

        outputs = self.registration.store
        playlist = outputs.file_by_key(task["m3u8Key"])
        if playlist is not None and playlist.get("videoId") != video_id:
            raise ValueError("Playlist file belongs to another video")
        if any(row.get("videoId") != video_id for row in outputs.segments(transcode_id)):
            raise ValueError("Segment file belongs to another video")

        lane = task.copy()
        self.registration.register(lane)
        outputs.save_transcode(dict(lane, status="FINISHED", finishTime=self.registration.clock()))
        status = self.readiness.advance(video_id, tuple(video.get("transcodeIds") or ()), video.get("status"))
        self.events.publish_transcode_completed(video_id, transcode_id, "")
        if status == "READY":
            self.on_ready(video_id)
