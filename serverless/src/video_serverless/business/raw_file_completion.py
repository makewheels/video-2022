"""Process an accepted raw upload in the same order as RawFileService."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from video_serverless.business.file_uploads import UploadFileError
from video_serverless.ports.raw_file_completion import CompletionTasks, RawCompletionQueue, RawFileStore, RawObjects

_GUARDED = {"READY", "TRANSCODING", "TRANSCODING_PARTLY_COMPLETE"}
_FINISHED = {"FINISHED", "FAILED", "TranscodeSuccess", "TranscodeFail", "TranscodeCancelled"}


@dataclass(frozen=True)
class RawCompletionRequests:
    store: RawFileStore
    queue: RawCompletionQueue

    def accept(self, video_id: str) -> None:
        video = self.store.video(video_id)
        if video is None:
            raise UploadFileError(22, "视频不存在, videoId = " + video_id)
        if video.get("status") == "READY":
            raise UploadFileError(25, "视频已就绪, videoId = " + video_id)
        file_id = video.get("rawFileId")
        file = self.store.file(file_id) if file_id is not None else None
        if file is None:
            raise UploadFileError(31, "文件不存在, fileId = " + (file_id or "null"))
        if file.get("fileStatus") != "READY":
            raise UploadFileError(32, "文件未就绪, fileId = " + file_id)
        self.queue.submit(video_id)


@dataclass(frozen=True)
class RawFileCompletion:
    store: RawFileStore
    objects: RawObjects
    tasks: CompletionTasks
    clock: Callable[[], datetime]
    youtube_raw_handoff: bool = False

    def _origin_video(self, old_file):
        if old_file is None or not self.objects.exists(old_file["key"]):
            return None
        video = self.store.video(old_file["videoId"])
        if video is None or video.get("status") != "READY":
            return None
        for lane in self.store.lanes(video["transcodeIds"]):
            if lane.get("status") not in _FINISHED or not self.objects.exists(lane["m3u8Key"]):
                return None
        return video

    def process(self, video_id: str) -> None:
        video = self.store.video(video_id)
        if video is None or video.get("status") in _GUARDED:
            return
        file = self.store.file(video["rawFileId"])
        if file is None:
            if self.store.video(video_id) is None:
                return
            raise RuntimeError("Raw upload file disappeared")
        youtube_handoff = self.youtube_raw_handoff and video.get("videoType") == "YOUTUBE"
        expected = {"expected_status": video["status"]} if youtube_handoff else {}
        if not self.store.update_status(video_id, "PREPARE_TRANSCODING", **expected):
            return
        if video.get("transcodeMode") == "LOCAL":
            return

        key = file["key"]
        try:
            digest = self.objects.md5(key)
        except Exception as error:
            if self.store.video(video_id) is None:
                return
            raise UploadFileError(1, "计算文件MD5失败，key = " + key) from error
        old_file = self.store.by_md5(digest)
        origin = self._origin_video(old_file)
        self.store.update_md5(file["_id"], digest)
        if origin is None:
            if youtube_handoff:
                self.tasks.transcode(video_id=video_id, youtube_raw_file_id=file["_id"])
                return
            if self.store.update_status(video_id, "TRANSCODING"):
                self.tasks.transcode(video_id)
                if video.get("videoType") != "YOUTUBE":
                    self.tasks.cover(video_id)
            return

        file.update(md5=digest, hasLink=True, linkFileId=old_file["_id"], linkFileKey=old_file["key"])
        if not self.store.save_file(file):
            return
        video["link"].update(hasLink=True, linkVideoId=old_file["videoId"])
        video.update(status="PREPARE_TRANSCODING", transcodeIds=origin.get("transcodeIds"),
                     coverId=origin.get("coverId"), ownerId=origin.get("ownerId"))
        if not self.store.save_video(video):
            return
        self.objects.delete(key)
        file.update(deleted=True, deleteTime=self.clock(), updateTime=self.clock())
        self.store.save_file(file)
        if self.store.update_status(video_id, "READY"):
            self.tasks.video_ready(video_id)
