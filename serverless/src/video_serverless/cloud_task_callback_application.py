"""POST /transcode/cloudFunctionCallback (M033)."""

import json
from datetime import timedelta
from hmac import compare_digest

from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult
from video_serverless.video_responses import video_result

CALLBACK_PATH = "/transcode/cloudFunctionCallback"


class CloudTaskCallbackApplication:
    def __init__(self, tasks, secret):
        self.tasks = tasks
        self.secret = secret

    def dispatch(self, request, body=b""):
        response = self.response(request, body)
        return CycleResult(response, "skipped")

    def response(self, request, content):
        if request.path != CALLBACK_PATH:
            return Response(404, b"")
        if request.method == "OPTIONS":
            return Response(200, b"", {"Allow": "POST,OPTIONS"})
        try:
            if request.method != "POST":
                raise ValueError
            body = json.loads(content)
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            body = Response.json({"code": 1, "message": "未知错误", "data": None}).body
            return Response(200, body, {"Content-Type": "application/json"})
        supplied = request.first_header("X-Callback-Secret") or ""
        if not self.secret or not self.secret.strip() or not compare_digest(self.secret.encode(), supplied.encode()):
            return Response(403, b"")
        result = video_result(None)
        return Response(self.handle(body), result.body, result.headers)

    def handle(self, body):
        task_id, attempt, status = (body.get(k) for k in ("taskId", "attemptId", "status"))
        if None in (task_id, attempt, status):
            return 400
        row = self.tasks.inbox.get(str(task_id))
        if row is None:
            return 404
        if row["attemptId"] != attempt or row["status"] in {"SUCCEEDED", "FAILED", "DEAD", "FALLBACK_PENDING"}:
            return 200
        if status == "FAILED":
            if row["status"] == "SUBMITTED":
                message = body.get("errorMessage")
                if message is not None and not isinstance(message, str):
                    message = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
                self.tasks.failure(row, message[:500] if message else message,
                                   body.get("retryable") not in (False, "false", "0"))
        elif status == "SUCCEEDED":
            key = body.get("outputManifestKey")
            snapshot = row.get("payloadSnapshot")
            if not snapshot or key != snapshot["outputDir"] + "/result.json":
                return 400
            if row["status"] == "SUBMITTED":
                claimed = self.tasks.inbox.change(row, dict(status="PROCESSING", resultManifestKey=key,
                                                  deadline=self.tasks.clock() + timedelta(minutes=5)))
                if claimed:
                    self.tasks.register(claimed)
        else:
            return 400
        return 200
