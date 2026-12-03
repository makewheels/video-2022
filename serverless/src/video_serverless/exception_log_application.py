"""Lookup of one legacy exception log through the shared request lifecycle."""

from dataclasses import dataclass, replace
from urllib.parse import parse_qsl

from video_serverless.ports.exception_journal import ExceptionLookup
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.public_video_application import _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.video_responses import _date, video_result

LOOKUP = "/exceptionLog/getById"
METHODS = {LOOKUP: None}
FORM_MEDIA_TYPE = "application/x-www-form-urlencoded"


@dataclass(frozen=True)
class ExceptionLogApplication:
    logs: ExceptionLookup
    cycle: RequestCycle

    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        content_type = (request.first_header("Content-Type") or "").partition(";")[0].strip().lower()
        if body and content_type == FORM_MEDIA_TYPE and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            values = parse_qsl(body.decode("utf-8", errors="replace"), keep_blank_values=True)
            request = replace(request, parameters=(*request.parameters, *values))

        def handle(metadata, identity):
            identifier = _string(metadata, "exceptionLogId")
            if identifier is None:
                identifier = _string(metadata, "exceptionLogId[]")
            if identifier is None:
                raise ValueError("Required request parameter 'exceptionLogId' for method parameter type String "
                                 "is not present")
            row = self.logs.find_by_id(identifier)
            return video_result(None if row is None else {**row, "createTime": _date(row["createTime"])})

        result = self.cycle.run(request, handle)
        if request.method == "HEAD":
            response = result.response
            head_response = response.with_headers({"Content-Length": str(len(response.body))})
            return replace(result, response=replace(head_response, body=b""))
        return result
