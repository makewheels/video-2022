from video_serverless.ports.rate_limit import RateLimitDecision, RateLimitStore
from video_serverless.ports.request_identity import RequestMetadata


def check_limit(store: RateLimitStore, request: RequestMetadata, client_id: str | None) -> RateLimitDecision:
    if client_id is not None:
        return store.consume(client_id, True)
    api_key = request.first_header("X-API-Key")
    if api_key is not None and api_key.strip():
        return store.consume(api_key, True)
    authorization = request.first_header("Authorization")
    if authorization is not None and authorization.startswith("Bearer "):
        return store.consume(authorization[7:], True)
    return store.consume(request.remote_addr, False)
