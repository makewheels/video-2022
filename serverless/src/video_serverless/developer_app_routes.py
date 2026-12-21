"""Optional M048 HTTP routes for the developer application."""

import json
import re
import secrets
import string
from dataclasses import dataclass
from uuid import uuid4

from video_serverless.adapters.mongo_developer_apps import MongoLegacyApps, MongoOAuthApps
from video_serverless.adapters.mongo_openapi_webhooks import MongoOpenAPIWebhooks
from video_serverless.adapters.mongo_users import MongoUserReads
from video_serverless.business.developer_apps import DeveloperApps
from video_serverless.business.developer_webhooks import DeveloperWebhooks
from video_serverless.business.openapi_webhooks import OpenAPIWebhooks
from video_serverless.business.request_identity import IdentityResolver
from video_serverless.http import Response
from video_serverless.openapi_webhook_routes import _wire
from video_serverless.ports.request_identity import RequestMetadata


def _body(request, strings=(), lists=()):
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError("Expected object")
    for key in strings:
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError("Expected text")
    for key in lists:
        items = data.get(key)
        if items is not None and (not isinstance(items, list) or
                                  any(item is not None and not isinstance(item, str) for item in items)):
            raise ValueError("Expected text array")
    return data


@dataclass(frozen=True)
class AppRoutes:
    apps: DeveloperApps
    users: IdentityResolver
    configs: MongoOpenAPIWebhooks
    webhooks: DeveloperWebhooks | None = None
    apps_enabled: bool = False

    def dispatch(self, request, accounts):
        path, method = request.path, request.method
        legacy = re.fullmatch(r"/developer/app/([^/]+)/(update|delete|regenerateSecret|testWebhook)", path)
        methods = {"update": "PUT", "delete": "DELETE", "regenerateSecret": "POST"}
        if self.webhooks is not None:
            methods["testWebhook"] = "POST"
        if ((method, path) in {("POST", "/developer/app/create"), ("GET", "/developer/app/list")}
                or legacy and method == methods.get(legacy[2])):
            meta = RequestMetadata(method, path, path, "", tuple(request.headers.items()), tuple(request.query.items()))
            owner = self.users.resolve(meta).user_id
            if legacy is None:
                if method == "POST":
                    data = self.apps.create_legacy(owner, _body(request, ("appName",)))
                else:
                    data = self.apps.list_legacy(owner)
            elif legacy[2] == "testWebhook":
                error = self.webhooks.test(owner, legacy[1])
                return Response.json({"code": int(error is not None), "message": error or "Test webhook sent",
                                      "data": None})
            elif method == "PUT":
                data = self.apps.update_legacy(owner, legacy[1], _body(request, ("webhookUrl",), ("webhookEvents",)))
            elif method == "DELETE":
                data = self.apps.legacy.delete_owned(owner, legacy[1])
            else:
                data = self.apps.rotate(owner, legacy[1])
        else:
            delete = re.fullmatch(r"/developer/apps/([^/]+)", path) if method == "DELETE" else None
            hooks = (re.fullmatch(r"/developer/apps/([^/]+)/webhooks", path)
                     if self.apps_enabled and method in {"GET", "POST"} else None)
            if self.apps_enabled and method == "DELETE":
                hooks = re.fullmatch(r"/developer/apps/([^/]+)/webhooks/([^/]+)", path)
            if not hooks and not delete and (method, path) not in {
                ("POST", "/developer/apps"), ("GET", "/developer/apps"), ("GET", "/developer/stats")
            }:
                return None
            body = None
            if method == "POST" and not hooks:
                body = _body(request, ("name", "description"), ("redirectUris", "scopes"))
            header = next((v for k, v in request.headers.items() if k.lower() == "authorization"), "")
            owner = accounts.tokens.identity(header, int(accounts.clock().timestamp()))
            if hooks:
                app_id = self.apps.oauth.owned_id(owner, hooks[1]) if owner else None
                if app_id is None:
                    return Response.json({"code": 1, "message": "App not found or access denied", "data": None})
                if method == "DELETE":
                    if not self.configs.delete_app_config(app_id, hooks[2]):
                        return Response.json({"code": 1, "message": "Webhook not found", "data": None})
                    data = None
                elif method == "POST":
                    body = _body(request, ("url",), ("events",))
                    service = OpenAPIWebhooks(self.configs, self.apps.clock, self.apps.uuid)
                    data = _wire(service.register(app_id, body.get("url"), body.get("events")))
                else:
                    data = [_wire(c) for c in self.apps.oauth.list_webhooks(app_id)]
                return Response.json({"code": 0, "message": "success", "data": data})
            if owner is None:
                return Response.json({"code": 1, "message": "Unauthorized: invalid or missing developer token",
                                      "data": None})
            if delete:
                data = self.apps.oauth.delete_owned(owner, delete[1])
            elif body is not None:
                data = self.apps.create_oauth(owner, body)
            elif path == "/developer/stats":
                data = self.apps.oauth.stats(owner)
            else:
                data = self.apps.list_oauth(owner)
        return Response.json({"code": 0, "message": "success", "data": data})


def build_app_routes(database_provider, accounts, webhook_post=None, *, apps_enabled=False):
    database = database_provider()
    apps = DeveloperApps(MongoLegacyApps(database), MongoOAuthApps(database), accounts.clock,
                         lambda: uuid4().hex,
                         lambda: "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(32)),
                         accounts.bcrypt)
    webhooks = DeveloperWebhooks(apps.legacy, accounts.clock, webhook_post) if webhook_post is not None else None
    return AppRoutes(apps, IdentityResolver(MongoUserReads(database_provider)),
                     MongoOpenAPIWebhooks(database_provider), webhooks, apps_enabled)
