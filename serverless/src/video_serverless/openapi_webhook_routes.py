from dataclasses import dataclass
from urllib.parse import unquote

from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.business.openapi_webhooks import OpenAPIWebhooks
from video_serverless.http import Response
from video_serverless.openapi_user_application import _result
from video_serverless.playback_json import _spring_object
from video_serverless.profile_json import _Object, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.routing_application import _ALL, _cross_origin
from video_serverless.user_application import UserBindingError
from video_serverless.user_responses import _date

_PATH = "/api/v1/webhooks"


def _config_id(path):
    parent, _, name = path.rpartition("/")
    return unquote(name.partition(";")[0]) if parent == _PATH else ""


def _decode(body, content_type):
    mime = (content_type or "").partition(";")[0].strip().lower()
    if mime != "application/json" and not (mime.startswith("application/") and mime.endswith("+json")):
        raise UserBindingError("Webhook JSON content type is required")
    fields = {"url": None, "events": None}
    for name, value in _spring_object(body, content_type):
        if name == "url":
            fields[name] = _string(value)
        if name == "events":
            if value is not None and (not isinstance(value, list) or isinstance(value, _Object)):
                raise UserBindingError("Webhook events must be an array")
            fields[name] = None if value is None else [_string(event) for event in value]
    return fields


def _wire(config):
    return {**config, "createTime": _date(config["createTime"]), "updateTime": _date(config["updateTime"])}


@dataclass(frozen=True)
class OpenAPIWebhookRoutes:
    webhooks: OpenAPIWebhooks
    oauth: OAuthAccess
    cycle: RequestCycle

    def matches(self, path):
        return path == _PATH or bool(_config_id(path))

    def dispatch(self, request, body=b""):
        def handle(metadata, _identity):
            config_id = _config_id(metadata.path)
            methods = ("DELETE", "OPTIONS") if config_id else ("GET", "HEAD", "POST", "OPTIONS")
            if metadata.method not in methods:
                raise UserBindingError("Request method is not supported")
            try:
                app_id = self.oauth.application_id(metadata.first_header("Authorization"))
            except OAuthIdentityError as error:
                response = Response.json({"code": error.status, "message": str(error)}, error.status)
                return Response(response.status, response.body, {"Content-Type": "application/json;charset=UTF-8"})
            if metadata.method == "OPTIONS":
                if metadata.first_header("Access-Control-Request-Method") is not None and _cross_origin(metadata):
                    return Response(200, b"", {"Allow": _ALL})
                return Response(200, b"", {"Allow": ",".join(methods), "Accept-Patch": ""})
            if metadata.method == "POST":
                fields = _decode(body, metadata.first_header("Content-Type"))
                return _result(_wire(self.webhooks.register(app_id=app_id, **fields)))
            if metadata.method == "DELETE":
                self.webhooks.delete(app_id=app_id, config_id=config_id)
                return _result()
            return _result([_wire(config) for config in self.webhooks.list(app_id=app_id)])

        result = self.cycle.run(request, handle)
        response = result.response
        if request.method == "OPTIONS" and "Allow" not in response.headers:
            return CycleResult(response.with_headers({"Allow": _ALL}), result.journal_status)
        if request.method == "HEAD":
            return CycleResult(Response(response.status, b"", response.headers), result.journal_status)
        return result
