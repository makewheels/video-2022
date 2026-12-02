import base64
from urllib.parse import parse_qs

from video_serverless.business.oauth import OAuthError


def exchange(request, tokens):
    headers = {k.lower(): v for k, v in request.headers.items()}
    params = request.query.copy()
    if headers.get("content-type", "").partition(";")[0].strip().lower() == "application/x-www-form-urlencoded":
        for key, values in parse_qs(request.body.decode(), keep_blank_values=True).items():
            params.setdefault(key, values[0])
    if request.path == "/oauth/revoke":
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
    header = headers.get("authorization", "")
    if header.startswith("Basic "):
        encoded = header[6:]
        if "=" not in encoded:
            encoded += "=" * (-len(encoded) % 4)
        decoded = base64.b64decode(encoded, validate=True).decode(errors="replace")
        if ":" in decoded:
            client, secret = decoded.split(":", 1)
    return tokens.issue(client, secret)
