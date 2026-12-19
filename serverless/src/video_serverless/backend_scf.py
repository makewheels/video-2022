"""Tencent Cloud SCF entry for the integrated backend (API Gateway HTTP trigger)."""

import base64
from urllib.parse import urlencode

from video_serverless.backend_runtime import get_legacy_runtime as get_runtime
from video_serverless.ports.request_identity import RequestMetadata


def _response(response):
    return {"isBase64Encoded": False, "statusCode": response.status,
            "headers": response.headers, "body": response.body.decode("utf-8", "replace")}


def _parameters(event):
    pairs = []
    for key, value in (event.get("queryString") or {}).items():
        values = value if isinstance(value, list) else [value]
        pairs.extend((key, str(item)) for item in values)
    return tuple(pairs)


def main_handler(event, context=None):
    path = event.get("path") or "/"
    if path == "/healthz":
        return {"isBase64Encoded": False, "statusCode": 200, "headers": {"Content-Type": "application/json"},
                "body": '{"status":"ok"}'}
    headers = event.get("headers") or {}
    host = headers.get("Host") or headers.get("host") or ""
    raw_query = urlencode(_parameters(event))
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body)
    else:
        body = body.encode()
    request = RequestMetadata(
        (event.get("httpMethod") or "GET").upper(), path, "https://" + host + path,
        (event.get("requestContext") or {}).get("sourceIp") or headers.get("X-Forwarded-For", ""),
        tuple((name, str(value)) for name, value in headers.items()),
        _parameters(event), raw_query or None)
    return _response(get_runtime().application.dispatch(request, body).response)