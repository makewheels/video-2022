"""Authorize the canonical video object namespace before contacting OSS."""

from dataclasses import dataclass

from video_serverless.ports.object_metadata import ObjectMetadata, ObjectMetadataReads
from video_serverless.ports.video_status import VideoStatusReads


class MetadataError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class VideoObjectMetadata:
    videos: VideoStatusReads
    objects: ObjectMetadataReads

    def read(self, user_id: str, key: str) -> ObjectMetadata:
        parts = key.split("/")
        if (len(parts) < 5 or parts[0] != "videos" or any(p in {"", ".", ".."} for p in parts)
                or "\\" in key):
            raise MetadataError(31, "文件不存在")
        if parts[1] != user_id:
            raise MetadataError(33, "文件和用户不匹配")
        video = self.videos.find(parts[3])
        if video is None:
            raise MetadataError(22, "视频不存在")
        if video.uploader_id != user_id:
            raise MetadataError(23, "视频与上传者不匹配")
        metadata = self.objects.head(key)
        if metadata is None:
            raise MetadataError(31, "文件不存在")
        return metadata
