"""Opt-in HTTP binding for legacy signed segment delivery."""

from dataclasses import dataclass

from video_serverless.business.access_fee_outbox import AccessFeeOutbox
from video_serverless.business.file_access import FileRedirects
from video_serverless.http import Response
from video_serverless.ports.file_access import FileAccessEvents
from video_serverless.ports.playback_signatures import AccessClaim
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, UserRequestError
from video_serverless.video_responses import video_result

FILE_ACCESS_PATH = "/file/access"


def _required(request, name):
    # Spring converts a repeated @RequestParam String from String[] to comma-separated text.
    values = [value for key, value in request.parameters if key == name]
    if not values:
        raise UserBindingError("Required file access parameter is missing")
    return ",".join(values)


@dataclass(frozen=True)
class FileAccessApplication:
    redirects: FileRedirects
    cycle: RequestCycle
    events: FileAccessEvents | None = None
    access_fees: AccessFeeOutbox | None = None

    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        if request.path != FILE_ACCESS_PATH:
            return CycleResult(Response.json({"message": "File access route not found"}, 404), "not_started")

        def handle(metadata, identity):
            if metadata.method not in {"GET", "HEAD"}:
                raise UserBindingError("Request method is not supported")
            resolution, file_id, timestamp, nonce, signature = (
                _required(metadata, name) for name in ("resolution", "fileId", "timestamp", "nonce", "sign")
            )
            claim = AccessClaim(*(metadata.first_parameter(name) for name in ("videoId", "clientId", "sessionId")),
                                resolution, file_id, timestamp, nonce)
            on_verified = (lambda: self.events.record(claim, metadata)) if self.events is not None else None
            if self.access_fees is None:
                result = self.redirects.get(claim, signature, on_verified=on_verified)
            else:
                def on_redirect(key):
                    self.access_fees.record(claim, metadata.remote_addr, key)

                result = self.redirects.get(claim, signature, on_redirect=on_redirect)
            if result.error_code is not None:
                message = {31: "文件不存在", 35: "文件访问签名无效"}[result.error_code]
                raise UserRequestError(result.error_code, message, result.detail)
            success = video_result(None)
            return Response(302, success.body, {**success.headers, "Location": result.url})

        result = self.cycle.run(request, handle)
        if request.method == "HEAD":
            response = result.response
            headers = {**response.headers, "Content-Length": str(len(response.body))}
            return CycleResult(Response(response.status, b"", headers), result.journal_status)
        return result
