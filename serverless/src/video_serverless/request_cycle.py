"""Portable, uninstalled request lifecycle; concrete routing and journal storage remain separate."""

from dataclasses import dataclass, field, replace
from typing import Callable, Literal

from video_serverless.business.rate_limit import check_limit
from video_serverless.business.request_identity import IdentityResolver
from video_serverless.http import Response
from video_serverless.ports.rate_limit import RateLimitStore
from video_serverless.ports.request_identity import RequestMetadata, ResolvedIdentity
from video_serverless.ports.request_journal import RequestJournal, RequestJournalEntry


def unknown_error_response(error: Exception) -> Response:
    # This is the verified generic fallback; domain-specific exception mapping is still separate.
    response = Response.json({"code": 1, "message": "未知错误", "data": None})
    return Response(response.status, response.body, {"Content-Type": "application/json"})


def _unauthorized() -> Response:
    response = Response.json({"code": 401, "message": "请先登录"}, 401)
    return Response(response.status, response.body, {"Content-Type": "application/json;charset=UTF-8"})


@dataclass(frozen=True)
class CycleResult:
    response: Response = field(repr=False)
    journal_status: Literal["saved", "skipped", "failed", "not_started"]


def with_rate_limit(
    request: RequestMetadata,
    dispatch: Callable[[], CycleResult],
    *,
    store: RateLimitStore | None,
    error_response: Callable[[Exception], Response] = unknown_error_response,
    client_id: str | None = None,
) -> CycleResult:
    if store is None or not (request.path == "/api/v1" or request.path.startswith("/api/v1/")):
        return dispatch()
    try:
        decision = check_limit(store, request, client_id)
    except Exception as error:
        return CycleResult(error_response(error), "not_started")

    headers = {
        "X-RateLimit-Limit": str(decision.minute_limit),
        "X-RateLimit-Remaining": str(decision.minute_remaining),
        "X-RateLimit-Reset": str(decision.reset),
        "X-RateLimit-Daily-Limit": str(decision.day_limit),
        "X-RateLimit-Daily-Remaining": str(decision.day_remaining),
    }
    if decision.retry_after:
        denied = Response.json({"error": "rate_limit_exceeded", "message": "请求频率超限",
                                "retryAfter": decision.retry_after}, 429)
        headers.update({"Content-Type": "application/json;charset=UTF-8", "Retry-After": str(decision.retry_after)})
        body = b"" if request.method == "HEAD" else denied.body
        return CycleResult(Response(denied.status, body, headers), "not_started")

    result = dispatch()
    return replace(result, response=result.response.with_headers(headers))


@dataclass(frozen=True)
class RequestCycle:
    identities: IdentityResolver
    journal: RequestJournal
    clock_ms: Callable[[], int]
    error_response: Callable[[Exception], Response] = unknown_error_response

    rate_limits: RateLimitStore | None = None

    def run(self, request: RequestMetadata, handler: Callable[[RequestMetadata, ResolvedIdentity], Response],
            *, protected: bool = False, client_id: str | None = None) -> CycleResult:
        return with_rate_limit(
            request, lambda: self._run(request, handler, protected=protected),
            store=self.rate_limits, error_response=self.error_response, client_id=client_id,
        )

    def _run(self, request: RequestMetadata, handler: Callable[[RequestMetadata, ResolvedIdentity], Response],
             *, protected: bool) -> CycleResult:
        try:
            identity = self.identities.resolve(request)
            # Legacy CheckToken performs a second lookup, without replacing PutToken's identity.
            if protected and self.identities.resolve(request).user is None:
                return CycleResult(_unauthorized(), "not_started")
        except Exception as error:
            return CycleResult(self.error_response(error), "not_started")

        started = self.clock_ms()
        try:
            response = handler(request, identity)
        except Exception as error:
            response = self.error_response(error)
        ended = self.clock_ms()
        if request.path in {"/file/access", "/heartbeat/add"}:
            return CycleResult(response, "skipped")
        entry = RequestJournalEntry(request, started, ended, response.status)
        try:
            # Finish synchronously before returning; no thread, retry or business replay.
            self.journal.save(entry)
        except Exception:
            # The caller sees a fixed diagnostic state, never raw credential-bearing exceptions.
            return CycleResult(response, "failed")
        return CycleResult(response, "saved")
