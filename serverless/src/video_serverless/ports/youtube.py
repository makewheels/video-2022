"""Outbound Hong Kong service contract."""

from dataclasses import dataclass
from typing import Protocol, TypedDict


class TransferFields(TypedDict):
    missionId: str
    fileId: str
    key: str
    provider: str
    getUploadCredentialsUrl: str
    fileUploadFinishCallbackUrl: str
    businessUploadFinishCallbackUrl: str


class VideoTransfer(TransferFields):
    youtubeVideoId: str
    videoId: str
    watchId: str


class FileTransfer(TransferFields):
    downloadUrl: str


@dataclass(frozen=True)
class YoutubeResponse:
    status: int
    body: bytes


class YoutubeService(Protocol):
    def get_file_extension(self, youtube_video_id: str) -> YoutubeResponse: ...
    def get_video_info(self, youtube_video_id: str) -> YoutubeResponse: ...
    def transfer_video(self, body: VideoTransfer) -> YoutubeResponse: ...
    def transfer_file(self, body: FileTransfer) -> YoutubeResponse: ...
    def health_check(self) -> YoutubeResponse: ...
    def proxy_health_check(self) -> YoutubeResponse: ...
