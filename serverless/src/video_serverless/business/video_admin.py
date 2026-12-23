"""Video detail access and partial uploader mutations."""

from dataclasses import dataclass

from video_serverless.business.video_search import CATEGORIES
from video_serverless.business.video_status import VideoStatusError
from video_serverless.ports.video_admin import VideoAdminStore


@dataclass(frozen=True)
class VideoAdmin:
    store: VideoAdminStore

    def get(self, video_id):
        doc = self.store.find(video_id)
        if doc is None:
            raise VideoStatusError(22, "视频不存在, videoId = " + video_id)
        return doc

    def detail(self, video_id, user_id):
        doc = self.get(video_id)
        if doc.get("visibility") not in ("PUBLIC", "UNLISTED"):
            if user_id is None or user_id != doc.get("uploaderId"):
                raise VideoStatusError(1, "该视频为私密视频")
        return doc

    def transcodes(self, video_id):
        self.get(video_id)
        return self.store.transcodes(video_id)

    def owned(self, video_id, user_id):
        doc = self.get(video_id)
        owner = doc.get("uploaderId")
        if user_id is None or user_id != owner:
            raise VideoStatusError(23, f"视频不属于user, videoId = {video_id}, ownerId = {owner}, userId = {user_id}")
        return doc

    def update(self, video_id, user_id, fields, *, watch_settings):
        self.owned(video_id, user_id)
        if watch_settings:
            patch = {"watch." + key: fields[key] for key in ("showUploadTime", "showWatchCount")
                     if fields.get(key) is not None}
        else:
            patch = {key: fields[key] for key in ("title", "description", "visibility", "category", "tags")
                     if key in fields and (fields[key] is not None or key in ("title", "description"))}
            if "visibility" in patch and patch["visibility"] not in ("PUBLIC", "PRIVATE", "UNLISTED"):
                raise VideoStatusError(1, "visibility不合法, visibility = " + patch["visibility"])
            if "category" in patch and patch["category"] not in CATEGORIES:
                raise ValueError("Invalid category")
        result = self.store.update_owned(video_id, user_id, patch)
        if result is None:
            self.get(video_id)
            raise VideoStatusError(23, "视频与上传者不匹配")
        return result
