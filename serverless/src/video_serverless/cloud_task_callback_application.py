"""Explicit entry points for an authenticated callback and a recovery timer."""

from dataclasses import dataclass

from video_serverless.business.cloud_task_callback import CloudTaskCallback


@dataclass(frozen=True)
class CloudTaskCallbackApplication:
    callbacks: CloudTaskCallback

    def callback(self, body):
        return self.callbacks.handle(body)

    def recover(self, limit=100):
        return self.callbacks.recover(limit)
