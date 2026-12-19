"""Shared read-only HTTP checks before runtime construction."""

from time import time_ns

from video_serverless.http import Response


def legacy_host(headers):
    for key, value in headers.items():
        if key.lower() in {"host", "x-forwarded-host"}:
            hosts = {host.strip().split(":")[0].lower().rstrip(".") for host in str(value).split(",")}
            if hosts & {"oneclick.video", "www.oneclick.video"}:
                return True
    return False


def preview_gate(event):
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
