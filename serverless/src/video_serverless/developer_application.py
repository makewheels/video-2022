import json
from datetime import UTC, datetime

from bson import ObjectId
from pymongo.errors import PyMongoError

from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.adapters.mongo_developer_accounts import MongoDeveloperAccounts
from video_serverless.business.developer_accounts import DeveloperAccounts
from video_serverless.http import Request, Response
from video_serverless.oauth_routes import OAUTH_EXCHANGE_PATHS, exchange_response


def _result(data=None, error=None):
    return Response.json({"code": int(error is not None), "message": error or "success", "data": data})


class DeveloperApplication:
    def __init__(self, accounts: DeveloperAccounts, app_routes=None, app_tokens=None, oauth=None):
        self.accounts = accounts
        self.app_routes = app_routes
        self.app_tokens = app_tokens
        self.oauth = oauth

    def dispatch(self, request: Request):
        try:
            if self.oauth is not None and request.method == "POST" and request.path in OAUTH_EXCHANGE_PATHS:
                headers = {key.lower(): value for key, value in request.headers.items()}
                return exchange_response(
                    path=request.path, authorization=headers.get("authorization"),
                    content_type=headers.get("content-type"), query=request.query.items(),
                    body=request.body, tokens=self.oauth,
                )
            if self.app_tokens is not None and request.method == "POST" and request.path in {
                "/developer/token/create", "/developer/token/verify"
            }:
                from video_serverless.developer_app_routes import _body
                if request.path.endswith("/create"):
                    body = _body(request, ("appId", "appSecret"))
                    return _result(self.app_tokens.create(body.get("appId"), body.get("appSecret")))
                claims = self.app_tokens.verify(_body(request, ("token",)).get("token"))
                return _result(claims) if claims else _result(error="Invalid or expired token")
            if self.app_routes is not None:
                response = self.app_routes.dispatch(request, self.accounts)
                if response is not None:
                    return response
            if (request.method, request.path) == ("GET", "/developer/me"):
                header = next((v for k, v in request.headers.items() if k.lower() == "authorization"), "")
                identity = self.accounts.tokens.identity(header, int(self.accounts.clock().timestamp()))
                if identity is None:
                    return _result(error="Unauthorized: invalid or missing developer token")
                account = self.accounts.store.by_id(identity)
                if account is None:
                    return _result(error="Developer not found")
                created = account.created
                return _result({"id": account.id, "email": account.email, "name": account.name,
                                "company": account.company, "status": account.status,
                                "createTime": created.astimezone(UTC).isoformat(timespec="milliseconds")
                                .replace("+00:00", "Z") if created else None})
            if request.method != "POST" or request.path not in ("/developer/register", "/developer/login"):
                return Response.json({"message": "Developer route not found"}, 404)
            data = json.loads(request.body)
            registering = request.path == "/developer/register"
            fields = ("email", "password", "name", "company") if registering else ("email", "password")
            if not isinstance(data, dict) or any(
                data.get(k) is not None and not isinstance(data[k], str) for k in fields
            ):
                return _result(error="未知错误")
            operation = self.accounts.register if registering else self.accounts.login
            return _result(operation(*(data.get(k) for k in fields)))
        except (ValueError, TypeError, PyMongoError):
            return _result(error="未知错误")


def build_developer_application(*, enabled=False, database_provider=None, jwt_secret=None, apps_enabled=False,
                                app_tokens_enabled=False, oauth_enabled=False, webhook_post=None):
    if not enabled:
        return None
    # bcrypt 由 deployment extra 提供（与 Java 同为 2a/成本 10）
    import bcrypt

    tokens = AccountTokens((jwt_secret or "").encode("utf-8"))
    accounts = DeveloperAccounts(MongoDeveloperAccounts(database_provider()), tokens, bcrypt,
                                 lambda: datetime.now(UTC), lambda: str(ObjectId()))
    app_routes = None
    app_tokens = None
    if apps_enabled or webhook_post is not None:
        from video_serverless.developer_app_routes import build_app_routes
        app_routes = build_app_routes(database_provider, accounts, webhook_post, apps_enabled=apps_enabled)
    if app_tokens_enabled:
        from video_serverless.adapters.app_tokens import AppTokens
        from video_serverless.adapters.mongo_developer_apps import MongoLegacyApps
        from video_serverless.business.app_tokens import ApplicationTokens
        apps = app_routes.apps.legacy if app_routes else MongoLegacyApps(database_provider())
        app_tokens = ApplicationTokens(apps, AppTokens(jwt_secret), accounts.clock)
    oauth = None
    if oauth_enabled:
        from uuid import uuid4

        from video_serverless.adapters.mongo_oauth import MongoOAuthStore
        from video_serverless.business.oauth import OAuthTokens
        database = database_provider()
        oauth = OAuthTokens(store=MongoOAuthStore(database_provider=lambda: database, ensure_indexes=True),
                            clock=accounts.clock,
                            new_token=lambda: uuid4().hex, check_password=bcrypt.checkpw)
    return DeveloperApplication(accounts, app_routes, app_tokens, oauth)
