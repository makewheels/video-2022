"""Tencent Cloud SCF entry for the integrated backend (API Gateway HTTP trigger)."""

import base64
import os
from urllib.parse import parse_qsl, urlencode

from video_serverless.backend_runtime import get_scf_runtime as get_runtime
from video_serverless.backend_runtime import preview_enabled
from video_serverless.http import Response
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.preview_http import legacy_host, preview_gate


def _response(response):
    return {"isBase64Encoded": False, "statusCode": response.status,
            "headers": response.headers, "body": response.body.decode("utf-8", "replace")}


# The SCF function URL gateway hands over query keys in lower case ("fileid" for "fileId").
# Restore the Spring MVC parameter names the business routes bind; names that are already
# lower case, or unknown, keep their exact spelling.
_QUERY_NAMES = {
    name.lower(): name
    for name in (
        "billId", "channelUserId", "clientId", "commentId", "coverId", "endDate", "endTime",
        "exceptionLogId", "fileId", "fileType", "getMyPlaylistByPage", "getPlayItemListDetail",
        "getPlaylistById", "getPlaylistByPage", "getPlaylistByVideoId", "pageSize", "parentId",
        "playbackNonce", "playbackSign", "playbackTime", "playlistId", "sessionId", "shortCode",
        "showVideoList", "sortBy", "startDate", "startTime", "tsIndex", "transcodeId", "userId",
        "versionCode", "videoId", "videoStatus", "watchId",
    )
}


def _parameter_name(key):
    # Spring MVC falls back to the bracketed name ("videoId[]") when the plain name is absent.
    base, suffix = (key[:-2], "[]") if key.endswith("[]") else (key, "")
    return _QUERY_NAMES.get(base.lower(), base) + suffix


def _parameters(event):
    query = event.get("queryString") or {}
    if isinstance(query, str):
        # Real SCF function URLs deliver the query as a URL-encoded string.
        query = parse_qsl(query, keep_blank_values=True)
    pairs = []
    for key, value in (query.items() if isinstance(query, dict) else query):
        values = value if isinstance(value, list) else [value]
        pairs.extend((_parameter_name(key), str(item)) for item in values)
    return tuple(pairs)


def _client_address(event, headers):
    # The real function URL event has no requestContext; the gateway passes the peer address
    # as an x-scf-* header, so look forwarding headers up case-insensitively.
    direct = (event.get("requestContext") or {}).get("sourceIp")
    if direct:
        return direct
    forwarded = {str(name).lower(): (str(value) if isinstance(value, str) else "")
                 for name, value in headers.items()}
    return forwarded.get("x-scf-remote-addr") or forwarded.get("x-forwarded-for") or ""


def _valid_page(query):
    if not isinstance(query, dict):
        return False
    for key, minimum in (("skip", 0), ("limit", 1)):
        value = query.get(key)
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            try:
                value = int(value)
            except ValueError:
                return False
        # Match the public list's signed Java int range.
        if type(value) is not int or not minimum <= value < 2**31:
            return False
    return True


def _preview_gate(event):
    denied = Response.text("Read-only preview", 403)
    if not isinstance(event, dict) or event.keys() & {"Type", "Time", "TriggerName", "Message", "Records"}:
        return denied
    headers = event.get("headers", {})
    context = event.get("requestContext", {})
    if not isinstance(headers, dict) or not isinstance(context, dict):
        return denied
    hosts = {key: value for key, value in headers.items() if key.lower() in {"host", "x-forwarded-host"}}
    strings = {key: value for key, value in hosts.items() if isinstance(value, str)}
    if legacy_host(strings):
        return Response.text("Misdirected request", 421)
    if len(strings) != len(hosts):
        return denied
    if event.get("body") not in (None, ""):
        return denied
    if event.get("httpMethod") != "GET" or not event.get("path"):
        return denied
    if any(context.get(key, expected) != expected for key, expected in (
        ("httpMethod", "GET"), ("method", "GET"), ("path", event["path"])
    )):
        return denied
    response = preview_gate(event)
    if response is not None:
        return response
    # Only the public list reaches here. SCF reads a single query source.
    if event.keys() & {"rawQueryString", "queryStringParameters", "multiValueQueryStringParameters"}:
        return denied
    query = event.get("queryString")
    if isinstance(query, str):
        # Real SCF function URLs deliver the query as a URL-encoded string.
        # Reject ambiguous duplicates before parsing into the gate's mapping form.
        names = [name for name, _ in parse_qsl(query, keep_blank_values=True)]
        if len(names) != len(set(names)):
            return denied
        query = dict(parse_qsl(query, keep_blank_values=True))
    if not _valid_page(query) or not isinstance(query.get("keyword", ""), str):
        return denied
    return None


def main_handler(event, context=None):
    if preview_enabled(os.environ, default="false"):
        response = _preview_gate(event)
        if response is not None:
            return _response(response)
    path = event.get("path") or "/"
    if path == "/healthz":
        return {"isBase64Encoded": False, "statusCode": 200, "headers": {"Content-Type": "application/json"},
                "body": '{"status":"ok"}'}
    headers = event.get("headers") or {}
    host = headers.get("Host") or headers.get("host") or ""
    parameters = _parameters(event)
    # The journal stores the re-encoded query; preserve repeated names in order.
    raw_query = urlencode(parameters, safe=",") or None
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body)
    else:
        body = body.encode()
    request = RequestMetadata(
        (event.get("httpMethod") or "GET").upper(), path, "https://" + host + path,
        _client_address(event, headers),
        tuple((name, str(value)) for name, value in headers.items()),
        parameters, raw_query)
    return _response(get_runtime().application.dispatch(request, body).response)
