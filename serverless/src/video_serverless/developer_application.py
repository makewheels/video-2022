import json
from datetime import UTC, datetime

from bson import ObjectId
from pymongo.errors import PyMongoError

from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.adapters.mongo_developer_accounts import MongoDeveloperAccounts
from video_serverless.business.developer_accounts import DeveloperAccounts
from video_serverless.http import Request, Response


def _result(data=None, error=None):
    return Response.json({"code": int(error is not None), "message": error or "success", "data": data})


class DeveloperApplication:
    def __init__(self, accounts: DeveloperAccounts):
        self.accounts = accounts

    def dispatch(self, request: Request):
        try:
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


def build_developer_application(*, enabled=False, database_provider=None, jwt_secret=None):
    if not enabled:
        return None
    # bcrypt 由 deployment extra 提供（与 Java 同为 2a/成本 10）
    import bcrypt

    tokens = AccountTokens((jwt_secret or "").encode("utf-8"))
    return DeveloperApplication(DeveloperAccounts(MongoDeveloperAccounts(database_provider()), tokens, bcrypt,
                                                 lambda: datetime.now(UTC), lambda: str(ObjectId())))
