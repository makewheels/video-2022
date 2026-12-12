"""HTTP adapter for synchronous OSS access log backfill."""

import json
from dataclasses import dataclass

from video_serverless.business.oss_access_backfill import InvalidBackfill, OssAccessBackfill
from video_serverless.business.oss_access_batches import DayResult
from video_serverless.http import Response
from video_serverless.request_cycle import RequestCycle
from video_serverless.user_responses import _payload

_PATH = "/admin/oss-access-logs/backfill"


def _parameters(request, body):
    if body:
        try:
            fields = json.loads(body)
        except (ValueError, RecursionError):
            raise InvalidBackfill("请求体必须为 JSON 对象") from None
        if not isinstance(fields, dict):
            raise InvalidBackfill("请求体必须为 JSON 对象")
    else:
        fields = {key: request.first_parameter(key) for key in ("startDate", "endDate")}
        force = request.first_parameter("force")
        if force is not None:
            if force not in ("true", "false"):
                raise InvalidBackfill("force 必须为 true 或 false")
            fields["force"] = force == "true"
    force = fields.get("force", False)
    if not isinstance(force, bool):
        raise InvalidBackfill("force 必须为 true 或 false")
    return fields.get("startDate"), fields.get("endDate"), force


@dataclass(frozen=True)
class OssAccessBackfillRoutes:
    backfill: OssAccessBackfill
    cycle: RequestCycle

    def matches(self, path):
        return path == _PATH

    def dispatch(self, request, body=b""):
        def handle(metadata, _identity):
            if metadata.method == "OPTIONS":
                return Response(200, b"", {"Allow": "POST,OPTIONS"})
            if metadata.method != "POST":
                return _payload(None, code=1, message="请求方法必须为 POST")
            try:
                start, end, force = _parameters(metadata, body)
                results = self.backfill.run(start_date=start, end_date=end, force=force)
            except InvalidBackfill as error:
                return _payload(None, code=1, message=str(error))

            data = {"dates": [{"date": day.isoformat(), "status": status.value} for day, status in results.items()]}
            if DayResult.FAILED in results.values():
                return _payload(data, code=1, message="补采失败")
            return _payload(data)

        return self.cycle.run(request, handle)
