"""FC entry point for the integrated backend. Direct events are private invocations."""

import base64
import binascii
import json
import os
from time import time_ns
from urllib.parse import parse_qsl, urlencode

from video_serverless.adapters.fc import to_fc
from video_serverless.backend_runtime import get_runtime, preview_enabled
from video_serverless.business.oss_daily_collection import OSS_DAILY_ACTIONS
from video_serverless.http import Response
from video_serverless.ports.request_identity import RequestMetadata


def _http(event, runtime):
    context = event.get("requestContext") or {}
    http = context.get("http") or {}
    path = http.get("path") or event.get("rawPath") or event.get("path") or "/"
    raw_query = event.get("rawQueryString")
    if raw_query is None:
        query = event.get("queryParameters") or event.get("queryStringParameters") or {}
        query = {**query, **(event.get("multiValueQueryStringParameters") or {})}
        raw_query = urlencode(query, doseq=True)
    metadata = RequestMetadata(
        (http.get("method") or event.get("httpMethod") or event.get("method") or "GET").upper(),
        path, runtime.base_url + path, http.get("sourceIp") or (context.get("identity") or {}).get("sourceIp", ""),
        tuple((key, str(value)) for key, value in (event.get("headers") or {}).items()),
        tuple(parse_qsl(raw_query, keep_blank_values=True)), raw_query or None)
    body = event.get("body") or ""
    try:
        body = base64.b64decode(body, validate=True) if event.get("isBase64Encoded") else body.encode()
    except (binascii.Error, ValueError, AttributeError, TypeError):
        return to_fc(Response.text("Invalid HTTP body", 400))
    return to_fc(runtime.application.dispatch(metadata, body).response)


def _preview_gate(event):
    denied = Response.text("Read-only preview", 403)
    if event.keys() & {"triggerName", "triggerTime", "action", "taskId", "taskIds", "payload"}:
        return denied
    context = event.get("requestContext", {})
    http = context.get("http", {}) if isinstance(context, dict) else None
    if not isinstance(http, dict):
        return denied
    methods = [item[key] for item, key in ((http, "method"), (event, "httpMethod"), (event, "method")) if key in item]
    paths = [item[key] for item, key in ((http, "path"), (event, "rawPath"), (event, "path")) if key in item]
    if not methods or any(method != "GET" for method in methods) or not paths or any(p != paths[0] for p in paths):
        return denied
    if paths[0] == "/healthCheck":
        return Response.text(f"ok {time_ns() // 1_000_000}")
    if paths[0] == "/healthz":
        return Response.json({"status": "ok"})
    if paths[0] != "/video/getPublicVideoList":
        return denied
    return None


def handler(event, context):
    event = json.loads(event) if isinstance(event, (bytes, str)) else event
    http_event = isinstance(event, dict) and any(
        key in event for key in ("requestContext", "httpMethod", "method", "path", "rawPath", "headers", "body"))
    preview = preview_enabled(os.environ)
    if (preview or os.environ.get("BACKEND_HTTP_ONLY", "").lower() == "true") and not http_event:
        raise ValueError("Backend accepts HTTP only")
    if http_event:
        for key, value in (event.get("headers") or {}).items():
            if key.lower() in {"host", "x-forwarded-host"}:
                hosts = {host.strip().split(":")[0].lower().rstrip(".") for host in str(value).split(",")}
                if hosts & {"oneclick.video", "www.oneclick.video"}:
                    return to_fc(Response.text("Misdirected request", 421))
        if preview:
            response = _preview_gate(event)
            if response is not None:
                return to_fc(response)
        return _http(event, get_runtime())
    runtime = get_runtime()
    if event is None and runtime.application.task_events is not None:
        return runtime.application.handle_event(event)
    # Replayed private events can retain timer metadata. Never discard their action or task scope.
    if ("triggerName" in event or "triggerTime" in event) and not event.keys() & {"action", "taskId", "taskIds"}:
        trigger_time = event.get("triggerTime")
        payload = event.get("payload") or {}
        event = json.loads(payload) if isinstance(payload, str) else payload
        event = {"action": "recover", **event}
        if event["action"] in OSS_DAILY_ACTIONS:
            event["triggerTime"] = trigger_time
    action = event.get("action")
    if action == "access-fee-recover" or action in OSS_DAILY_ACTIONS:
        return runtime.application.handle_event(event)
    targeted = "taskId" in event or "taskIds" in event
    if targeted and action in (None, "recover", "timer"):
        return runtime.application.handle_event(event)
    if runtime.application.task_events is not None:
        if action == "consume" and targeted and not {"taskId", "attemptId", "deliveryCount"} <= event.keys():
            return runtime.application.handle_event(event | {"action": "task-accepted"})
        if action == "task-accepted" or not event:
            return runtime.application.handle_event(event)
    if action == "recover" or (action == "timer" and runtime.application.task_events is not None):
        return runtime.recover(event.get("limit", 100))
    if action == "local-scan":
        if runtime.local_scan is None:
            raise ValueError("Video tasks disabled")
        return runtime.local_scan.scan(event["videoId"], event.get("fileId"))
    if action == "requeue" and runtime.application.task_deadlines is not None:
        row = runtime.application.task_deadlines.requeue(event["taskId"], event["reason"])
        return {"requeued": row is not None}
    if action == "consume":
        if runtime.raw is None:
            raise ValueError("Video tasks disabled")
        return {"consumed": bool(runtime.raw.consume(event["taskId"], event["attemptId"], event["deliveryCount"]))}
    raise ValueError("Unsupported backend event")
