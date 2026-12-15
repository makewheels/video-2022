"""Explicit ASGI factory for isolated user validation; stable prototype app is unchanged."""

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.routing import Route

from video_serverless.adapters.asgi_metadata import from_asgi_metadata
from video_serverless.exception_log_application import LOOKUP
from video_serverless.oauth_routes import OAUTH_EXCHANGE_PATHS


def create_user_asgi(application):
    webhooks = getattr(application, "openapi_webhooks", None)
    # Webhook registration rejects forms in the route after OAuth, without binding form parameters.
    allow_unbound_form_at = webhooks.matches if webhooks is not None else None

    async def receive(request):
        metadata = from_asgi_metadata(
            request, allow_urlencoded=request.url.path in OAUTH_EXCHANGE_PATHS | {LOOKUP},
            allow_unbound_form_at=allow_unbound_form_at,
        )
        body = await request.body()
        result = await run_in_threadpool(application.dispatch, metadata, body)
        response = result.response
        return Response(response.body, status_code=response.status, headers=response.headers)

    return Starlette(routes=[Route("/{path:path}", receive,
                                  methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])])
