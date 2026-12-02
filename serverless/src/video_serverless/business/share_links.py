"""Legacy video shares and optional expiry, playlist and external destinations."""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from urllib.parse import quote, urlsplit

from video_serverless.ports.share_links import ShareConflict, ShareStore


def _segment(value):
    return isinstance(value, str) and value and value not in {".", ".."} and all(
        c.isalnum() or c in "-_." for c in value)


@dataclass(frozen=True)
class ShareLinks:
    store: ShareStore
    short_code: Callable[[], str]
    now: Callable[[], datetime]

    def create(self, video_id, user_id):
        if not self.store.video_exists(video_id):
            return None
        existing = self.store.for_creator(video_id, user_id)
        for _ in range(16):
            if existing is not None:
                return existing
            document = {"videoId": video_id, "shortCode": self.short_code(),
                        "clickCount": 0, "createTime": self.now()}
            if user_id is not None:
                document["createdBy"] = user_id
            try:
                return self.store.insert(document)
            except ShareConflict:
                existing = self.store.for_creator(video_id, user_id)
        if existing is None:
            raise ShareConflict("Could not allocate a unique share code")
        return existing

    def stats(self, code):
        return self.store.by_code(code)

    def resolve(self, code, referrer=None):
        location = self._destination(self.store.by_code(code))
        if location is not None:
            try:
                self.store.record_click(code, referrer)
            except Exception:
                # A failed analytics write must leave the resolved redirect usable.
                pass
        return location

    def _destination(self, row):
        if row is None or row.get("status", "ACTIVE") != "ACTIVE":
            return None
        expiry = row.get("expiresAt")
        if expiry is not None and (not isinstance(expiry, datetime) or expiry.tzinfo is None or expiry <= self.now()):
            return None
        if "externalUrl" in row:
            url = row["externalUrl"]
            if not isinstance(url, str) or not url.isascii() or not url.isprintable() or " " in url or "\\" in url:
                return None
            try:
                parts = urlsplit(url)
                _ = parts.port  # urlsplit validates port syntax on access.
                if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
                    return url
            except ValueError:
                pass
            return None
        if "playlistId" in row:
            playlist, watch = row["playlistId"], row.get("watchId")
            if _segment(playlist) and _segment(watch):
                return f"/watch/{quote(watch)}?list={quote(playlist)}"
            return None
        video = row.get("videoId")
        return "/watch/" + quote(video) if _segment(video) else None
