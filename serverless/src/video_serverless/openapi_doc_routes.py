"""Opt-in documentation resources shared by the FC and ASGI HTTP entrypoints."""

import json
from html import escape
from urllib.parse import urlencode

from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.http import Response
from video_serverless.openapi_doc_spec import legacy_openapi_spec
from video_serverless.request_cycle import CycleResult, unknown_error_response

_SPEC = "/api/v1/openapi"
_YAML = _SPEC + ".yaml"
_CONFIG = _SPEC + "/swagger-config"
_DOCS = "/api/docs"
_INDEX = "/api/swagger-ui/index.html"
_PATHS = frozenset({_SPEC, _YAML, _CONFIG, _DOCS, _INDEX})
_ALLOW = {"Allow": "GET,HEAD,OPTIONS"}


def _json(value):
    response = Response.json(value)
    return response.with_headers({"Content-Type": "application/json"})


def _reference(spec):
    title = escape(spec["info"]["title"])
    operations = "".join(
        f"<li><code>{escape(method.upper())} {escape(path)}</code> {escape(operation['summary'])}</li>"
        for path, methods in spec["paths"].items()
        for method, operation in methods.items()
    )
    sections = []
    for name, schema in spec["components"]["schemas"].items():
        examples = {field: prop["example"] for field, prop in schema["properties"].items() if "example" in prop}
        sections.append(f"<details><summary>{escape(name)}</summary>"
                        f"<pre>{escape(json.dumps(examples, ensure_ascii=False, indent=2))}</pre></details>")
    return Response(
        200,
        (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" '
         f'content="width=device-width, initial-scale=1"><title>{title}</title>'
         f'<h1>{title}</h1><p><a href="{_SPEC}">OpenAPI JSON</a></p>'
         f'<h2>接口</h2><ul>{operations}</ul><h2>示例</h2>{"".join(sections)}</html>').encode(),
        {"Content-Type": "text/html; charset=utf-8"},
    )


class OpenAPIDocRoutes:
    def __init__(self, *, oauth: OAuthAccess):
        self._oauth = oauth
        spec = legacy_openapi_spec()
        document = _json(spec)
        self._responses = {
            _SPEC: document,
            # JSON is valid YAML 1.2. Reuse the same document without a YAML dependency.
            _YAML: document.with_headers({"Content-Type": "application/vnd.oai.openapi"}),
            _CONFIG: _json({"configUrl": _CONFIG, "url": _SPEC, "validatorUrl": ""}),
            _INDEX: _reference(spec),
        }

    def matches(self, path):
        return path in _PATHS

    def dispatch(self, request):
        response = self._dispatch(request)
        if request.method == "HEAD":
            response = Response(response.status, b"", {**response.headers, "Content-Length": str(len(response.body))})
        return CycleResult(response, "not_started")

    def _dispatch(self, request):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.path == _INDEX:
                return Response(405, b"", _ALLOW)
            # Spring MVC's method mismatch is handled by the legacy global exception handler.
            return unknown_error_response(ValueError("Request method is not supported"))
        if request.path == _YAML:
            # Springdoc's suffix route falls outside the /api/v1/openapi/** interceptor exclusion.
            try:
                self._oauth.application_id(request.first_header("Authorization"))
            except OAuthIdentityError as error:
                return Response.json({"code": error.status, "message": str(error)}, error.status).with_headers(
                    {"Content-Type": "application/json;charset=UTF-8"},
                )
            except Exception as error:
                return unknown_error_response(error)
        if request.method == "OPTIONS":
            return Response(200, b"", _ALLOW)
        if request.path == _DOCS:
            query = urlencode(request.parameters)
            return Response(302, b"", {"Location": _INDEX + ("?" + query if query else "")})
        return self._responses[request.path]
