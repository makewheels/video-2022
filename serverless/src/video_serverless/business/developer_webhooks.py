from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from video_serverless.ports.developer_apps import LegacyAppStore


@dataclass(frozen=True)
class DeveloperWebhooks:
    apps: LegacyAppStore
    clock: Callable[[], datetime]
    post: Callable[[str, str, dict, str], int | None]

    def test(self, owner: str | None, app_id: str) -> str | None:
        app = self.apps.by_app_id(app_id)
        if app is None:
            return "App not found"
        if owner is None or owner != app.get("userId"):
            return "App does not belong to this user"
        event = "test.ping"
        if app.get("webhookUrl") and event in (app.get("webhookEvents") or []):
            # Field order matches Fastjson 1.2.83 JSONObject for these four keys.
            now = self.clock()
            envelope = {"data": {"message": "This is a test webhook event"}, "appId": app_id,
                        "event": event, "timestamp": int(now.timestamp()) * 1000 + now.microsecond // 1000}
            self.post(app["webhookUrl"], event, envelope, app["webhookSecret"])
        return None
