"""Isolated on_ready callback for a persisted READY video."""

from collections.abc import Callable
from dataclasses import dataclass

from video_serverless.business.openapi_webhooks import WebhookEventPublisher
from video_serverless.ports.raw_file_completion import RawFileStore


def _required(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid {field}")
    return value


@dataclass(frozen=True)
class VideoReadyEffects:
    store: RawFileStore
    change_object_storage_class: Callable[[str, str], None]
    publisher: WebhookEventPublisher

    def __call__(self, video_id: str) -> None:
        video = self.store.video(_required(video_id, "videoId"))
        if not isinstance(video, dict) or video.get("_id") != video_id or video.get("status") != "READY":
            raise ValueError("Expected a matching READY video")
        uploader_id = _required(video.get("uploaderId"), "uploaderId")
        link = video.get("link")
        if not isinstance(link, dict) or not isinstance(link.get("hasLink"), bool):
            raise ValueError("Invalid link.hasLink")

        if not link["hasLink"]:
            file_id = _required(video.get("rawFileId"), "rawFileId")
            raw = self.store.file(file_id)
            if (not isinstance(raw, dict) or raw.get("_id") != file_id
                    or raw.get("videoId", video_id) != video_id or raw.get("deleted")
                    or raw.get("hasLink") or raw.get("fileType", "RAW_VIDEO") != "RAW_VIDEO"):
                raise ValueError("Expected a matching original file")
            key = _required(raw.get("key"), "key")
            if raw.get("storageClass") != "IA":
                self.change_object_storage_class(key, "IA")
                if not self.store.save_file({**raw, "storageClass": "IA"}):
                    raise RuntimeError("Failed to save raw file storage class")

        self.publisher.publish_video_upload_completed(video_id, uploader_id)
