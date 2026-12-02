"""Explicit entry points for an authenticated callback and a recovery timer."""

import hmac
import json
from dataclasses import dataclass, field

from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CloudTaskSubmission
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult

CALLBACK_PATH = "/transcode/cloudFunctionCallback"


@dataclass(frozen=True)
class CloudTaskCallbackApplication:
    callbacks: CloudTaskCallback

    submissions: CloudTaskSubmission | None = None
    secret: str = field(default="", repr=False)

    def dispatch(self, request, body):
        if request.method == "OPTIONS":
            return CycleResult(Response(200, b"", {"Allow": "POST,OPTIONS"}), "not_started")
        if request.method != "POST":
            return CycleResult(Response(405, b"", {"Allow": "POST"}), "not_started")
        supplied = request.first_header("X-Callback-Secret") or ""
        if not self.secret or not hmac.compare_digest(supplied.encode(), self.secret.encode()):
            return CycleResult(Response.text("", 403), "not_started")
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeError):
            return CycleResult(Response.text("", 400), "not_started")
        status = self.callback(payload)
        return CycleResult(Response.json({"code": 0, "message": "success", "data": None}, status), "skipped")

    def callback(self, body):
        if self.submissions and isinstance(body, dict) and all(
                isinstance(body.get(key), str) for key in ("taskId", "attemptId", "status")):
            row = self.submissions.inbox.get(body["taskId"])
            if row and row.get("operation"):
                return self.submissions.callback(row, body)
        return self.callbacks.handle(body)

    def recover(self, limit=100):
        return self.callbacks.recover(limit)
