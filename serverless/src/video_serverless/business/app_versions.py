"""App release publication and update decisions."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from video_serverless.ports.app_versions import AppVersionRepository


@dataclass(frozen=True)
class AppVersions:
    repository: AppVersionRepository
    now: Callable[[], datetime]

    def check(self, platform, version_code):
        latest = self.repository.latest(platform)
        fields = ("versionCode", "versionName", "versionInfo", "downloadUrl")
        response = {key: None for key in fields}
        if latest is None:
            return {**response, "hasUpdate": False, "isForceUpdate": None}
        response = {key: latest.get(key) for key in fields}
        behind = version_code is not None and version_code < latest["versionCode"]
        minimum = latest.get("minSupportedVersionCode")
        forced = latest.get("isForceUpdate") is True or (behind and minimum is not None and version_code < minimum)
        return {**response, "hasUpdate": behind, "isForceUpdate": behind and forced}

    def publish(self, fields):
        now = self.now()
        release = {**fields, "createTime": now, "updateTime": now}
        return {**release, "id": self.repository.insert(release)}
