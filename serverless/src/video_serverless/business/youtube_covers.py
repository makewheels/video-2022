"""Prepare YouTube thumbnail transfers and handle their separate business callback."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import tzinfo

from video_serverless.business.cloud_covers import FC_COVER, MPS_COVER
from video_serverless.ports.cloud_covers import CoverObjects, YoutubeCoverStore
from video_serverless.ports.local_covers import CoverClock, CoverIds
from video_serverless.ports.youtube import FileTransfer, YoutubeService

YOUTUBE_COVER_CALLBACK_PATH = "/cover/youtubeUploadFinishCallback"


@dataclass(frozen=True)
class YoutubeCoverCompletion:
    store: YoutubeCoverStore
    objects: CoverObjects
    clock: CoverClock

    def finish(self, cover_id: str) -> int:
        cover = self.store.cover(cover_id)
        if cover is None:
            return 41
        if cover.get("provider") in (FC_COVER, MPS_COVER):
            key = cover.get("key")
            if not key or self.objects.cover_metadata(key) is None:
                return 31
        # This callback only updates Cover. /file/uploadFinish handles the File independently.
        return 0 if self.store.mark_youtube_cover_ready(cover_id, self.clock()) else 41


class YoutubeCoverTransferError(RuntimeError):
    pass


@dataclass(frozen=True)
class YoutubeCoverTransfer:
    store: YoutubeCoverStore
    youtube: YoutubeService
    ids: CoverIds
    clock: CoverClock
    timezone: tzinfo
    access_base_url: str
    mission_id: Callable[[], str]
    callback_url: Callable[[str, dict[str, str]], str]

    def submit(self, video_id: str, user_token: str) -> str:
        video = self.store.video(video_id)
        if not video or video.get("videoType") != "YOUTUBE" or video.get("provider") != "ALIYUN_OSS":
            raise YoutubeCoverTransferError("Expected an OSS-backed YouTube video")
        try:
            download_url = video["youTube"]["videoInfo"]["snippet"]["thumbnails"]["standard"]["url"]
        except (KeyError, TypeError):
            raise YoutubeCoverTransferError("Missing standard YouTube thumbnail") from None
        if not isinstance(download_url, str) or not download_url:
            raise YoutubeCoverTransferError("Missing standard YouTube thumbnail")

        user_id, provider = video["uploaderId"], video["provider"]
        filename = download_url.rsplit("/", 1)[-1]
        extension = filename.rpartition(".")[2] if "." in filename else ""
        file_id, cover_id = self.ids.long_id("f_"), self.ids.long_id("c_")
        month = video["createTime"].astimezone(self.timezone).strftime("%Y%m")
        key = f"videos/{user_id}/{month}/{video_id}/cover/{cover_id}/{file_id}.{extension}"
        now = self.clock()
        self.store.save_file({
            "_id": file_id, "uploaderId": user_id, "videoId": video_id, "fileType": "COVER", "videoType": "YOUTUBE",
            "fileStatus": "CREATED", "provider": provider, "key": key, "extension": extension,
            "rawFilename": filename, "createTime": now, "updateTime": now, "deleted": False, "hasLink": False,
        })
        self.store.save_cover({
            "_id": cover_id, "userId": user_id, "videoId": video_id, "fileId": file_id, "provider": "YOUTUBE_COVER",
            "status": "CREATED", "extension": extension, "key": key, "accessUrl": self.access_base_url + key,
            "createTime": now,
        })
        file_parameters = {"fileId": file_id, "token": user_token}
        body = FileTransfer(
            missionId=self.mission_id(), fileId=file_id, key=key, provider=provider, downloadUrl=download_url,
            getUploadCredentialsUrl=self.callback_url("/file/getUploadCredentials", file_parameters),
            fileUploadFinishCallbackUrl=self.callback_url("/file/uploadFinish", file_parameters),
            businessUploadFinishCallbackUrl=self.callback_url(YOUTUBE_COVER_CALLBACK_PATH, {
                "coverId": cover_id, "token": user_token,
            }),
        )
        try:
            response = self.youtube.transfer_file(body)
        except (OSError, EOFError):
            raise YoutubeCoverTransferError("YouTube cover transfer response unavailable") from None
        if not 200 <= response.status < 300:
            raise YoutubeCoverTransferError(f"YouTube cover transfer rejected (HTTP {response.status})")
        self.store.attach_cover(video_id, cover_id)
        return cover_id
