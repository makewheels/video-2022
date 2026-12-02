from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from video_serverless.ports.app_tokens import AppTokenCodec
from video_serverless.ports.developer_apps import LegacyAppStore


@dataclass(frozen=True)
class ApplicationTokens:
    apps: LegacyAppStore
    codec: AppTokenCodec
    clock: Callable[[], datetime]

    def create(self, app_id, secret):
        app = self.apps.by_app_id(app_id) if app_id else None
        if not app or app.get("status") != "active" or secret is None or secret != app.get("appSecret"):
            raise ValueError("Invalid app credentials")
        return {"token": self.codec.issue(app["appId"], app["userId"], int(self.clock().timestamp()))}

    def verify(self, token):
        return self.codec.verify(token, self.clock().timestamp())
