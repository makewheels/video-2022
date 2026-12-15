import base64
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import parse_qsl

from video_serverless.business.oauth import OAuthError, OAuthTokens
from video_serverless.http import Response
from video_serverless.request_cycle import RequestCycle

TOKEN_PATH = "/oauth/token"
REVOKE_PATH = "/oauth/revoke"
OAUTH_EXCHANGE_PATHS = frozenset({TOKEN_PATH, REVOKE_PATH})


@dataclass(frozen=True)
class OAuthRoutes:
    tokens: OAuthTokens
    cycle: RequestCycle

    def dispatch(self, request, body):
        def handle(metadata, _identity):
            return exchange_response(
                path=metadata.path,
                authorization=metadata.first_header("Authorization"),
                content_type=metadata.first_header("Content-Type"),
                query=metadata.parameters,
                body=body,
                tokens=self.tokens,
            )

        return self.cycle.run(request, handle)


def exchange_response(*, path, authorization, content_type, query, body, tokens):
    values = defaultdict(list)
    parameters = list(query)
    if (content_type or "").partition(";")[0].strip().lower() == "application/x-www-form-urlencoded":
        parameters.extend(parse_qsl(body.decode(), keep_blank_values=True))
    for key, value in parameters:
        values[key].append(value)
    # Spring binds repeated String parameters as a comma-separated value in servlet order.
    params = {key: ",".join(items) for key, items in values.items()}
    try:
        data = _exchange(path=path, authorization=authorization or "", params=params, tokens=tokens)
    except OAuthError as error:
        return Response.json({"code": 1, "message": str(error), "data": None})
    return Response.json({"code": 0, "message": "success", "data": data})


def _exchange(*, path, authorization, params, tokens):
    if path == REVOKE_PATH:
        if "token" not in params:
            raise ValueError("Missing token")
        tokens.revoke(params["token"])
        return None
    grant = params.get("grant_type")
    if grant is None:
        raise ValueError("Missing grant_type")
    if grant == "refresh_token":
        return tokens.refresh(params.get("refresh_token"))
    if grant != "client_credentials":
        raise OAuthError("Unsupported grant_type: " + grant)
    client, secret = params.get("client_id"), params.get("client_secret")
    if authorization.startswith("Basic "):
        encoded = authorization[6:]
        if "=" not in encoded:
            encoded += "=" * (-len(encoded) % 4)
        decoded = base64.b64decode(encoded, validate=True).decode(errors="replace")
        if ":" in decoded:
            client, secret = decoded.split(":", 1)
    return tokens.issue(client, secret)
