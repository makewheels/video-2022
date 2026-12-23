"""Explicit entry points for an authenticated callback and a recovery timer."""

import hmac
import json
from dataclasses import dataclass, field

from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CloudTaskSubmission
from video_serverless.business.youtube_covers import YOUTUBE_COVER_CALLBACK_PATH, YoutubeCoverCompletion
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult

CALLBACK_PATH = "/transcode/cloudFunctionCallback"


@dataclass(frozen=True)
class CloudTaskCallbackApplication:
    callbacks: CloudTaskCallback | None

    submissions: CloudTaskSubmission | None = None
    secret: str = field(default="", repr=False)
    youtube_covers: YoutubeCoverCompletion | None = None

    def dispatch(self, request, body):
        if request.path == YOUTUBE_COVER_CALLBACK_PATH:
            if self.youtube_covers is None:
                return CycleResult(Response(404, b"", {}), "not_started")
            return self.youtube_upload_finish(request)
        if self.callbacks is None:
            return CycleResult(Response(503, b"", {}), "not_started")
        if request.method == "OPTIONS":
            return CycleResult(Response(200, b"", {"Allow": "POST,OPTIONS"}), "not_started")
        if request.method != "POST":
            return CycleResult(Response(405, b"", {"Allow": "POST"}), "not_started")
        if not self._authorized(request):
            return CycleResult(Response.text("", 403), "not_started")
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeError):
            return CycleResult(Response.text("", 400), "not_started")
        status = self.callback(payload)
        return CycleResult(Response.json({"code": 0, "message": "success", "data": None}, status), "skipped")

    def _authorized(self, request):
        supplied = request.first_header("X-Callback-Secret") or ""
        return bool(self.secret.strip()) and hmac.compare_digest(supplied.encode(), self.secret.encode())

    def youtube_upload_finish(self, request):
        if request.method == "OPTIONS":
            return CycleResult(Response(200, b"", {"Allow": "GET,HEAD,OPTIONS"}), "not_started")
        if request.method not in {"GET", "HEAD"}:
            return CycleResult(Response(405, b"", {"Allow": "GET,HEAD"}), "not_started")
        cover_id = request.first_parameter("coverId")
        if cover_id is None:
            return CycleResult(Response(400, b"", {}), "not_started")
        if not self._authorized(request):
            return CycleResult(Response(403, b"", {}), "not_started")
        try:
            code = self.youtube_covers.finish(cover_id)
        except OSError:
            return CycleResult(Response(500, b"", {}), "skipped")
        message = {0: "success", 31: "文件不存在", 41: "封面不存在"}[code]
        response = Response.json({"code": code, "message": message, "data": None})
        if request.method == "HEAD":
            response = Response(response.status, b"", response.headers)
        return CycleResult(response, "skipped")

    def callback(self, body):
        if self.callbacks is None:
            raise ValueError("Video tasks disabled")
        if self.submissions and isinstance(body, dict) and all(
                isinstance(body.get(key), str) for key in ("taskId", "attemptId", "status")):
            row = self.submissions.inbox.get(body["taskId"])
            if row and row.get("operation"):
                return self.submissions.callback(row, body)
        return self.callbacks.handle(body)

    def recover(self, limit=100):
        if self.callbacks is None:
            raise ValueError("Video tasks disabled")
        count = self.callbacks.recover(limit)
        if self.submissions is not None and self.submissions.guard is not None:
            count += self.submissions.recover(limit)
        return count
