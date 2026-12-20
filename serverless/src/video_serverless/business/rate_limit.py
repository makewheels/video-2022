from video_serverless.ports.rate_limit import RateLimitDecision, RateLimitStore
from video_serverless.ports.request_identity import RequestMetadata


def application_key(request: RequestMetadata, client_id: str | None) -> str | None:
    if client_id is not None:
        return client_id
    api_key = request.first_header("X-API-Key")
    return api_key if api_key and api_key.strip() else None


def check_limit(store: RateLimitStore, request: RequestMetadata, client_id: str | None) -> RateLimitDecision:
    key = application_key(request, client_id)
    if key is not None:
        return store.consume(key, True)
    authorization = request.first_header("Authorization")
    if authorization is not None and authorization.startswith("Bearer "):
        return store.consume(authorization[7:], True)
    return store.consume(request.remote_addr, False)
