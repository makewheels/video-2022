"""ASGI entry for the integrated backend on a server; the FC event envelope is not used."""

from urllib.parse import parse_qsl

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from video_serverless.backend_runtime import get_legacy_runtime as get_runtime
from video_serverless.ports.request_identity import RequestMetadata

_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


def metadata(request: Request) -> RequestMetadata:
    raw = request.scope.get("raw_path")
    path = raw.decode("latin-1") if raw else request.url.path
    base = str(request.base_url).rstrip("/")
    client = request.client.host if request.client is not None else ""
    headers = tuple((name.decode("latin-1"), value.decode("latin-1"))
                    for name, value in request.scope.get("headers", []))
    raw_query = request.url.query or ""
    return RequestMetadata(request.method.upper(), path, base + path, client, headers,
                           tuple(parse_qsl(raw_query, keep_blank_values=True)), raw_query or None)


@app.api_route("/{path:path}", methods=_METHODS)
async def receive(request: Request):
    body = await request.body()
    result = await run_in_threadpool(get_runtime().application.dispatch, metadata(request), body)
    response = result.response
    return Response(content=response.body, status_code=response.status, headers=response.headers)