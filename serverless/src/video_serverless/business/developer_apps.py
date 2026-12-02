from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable

from video_serverless.ports.developer_accounts import BCrypt
from video_serverless.ports.developer_apps import LegacyAppStore, OAuthAppStore


def _view(record, fields):
    result = {key: record.get(key) for key in fields}
    for key, value in result.items():
        if isinstance(value, datetime):
            result[key] = value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return result


LEGACY = ("id", "appName", "appId", "appSecret", "userId", "webhookUrl", "webhookSecret",
          "webhookEvents", "status", "createdAt", "updatedAt")
OAUTH = ("id", "clientId", "name", "description", "redirectUris", "scopes", "rateLimitTier",
         "status", "createTime")


@dataclass(frozen=True)
class DeveloperApps:
    legacy: LegacyAppStore
    oauth: OAuthAppStore
    clock: Callable[[], datetime]
    uuid: Callable[[], str]
    secret: Callable[[], str]
    bcrypt: BCrypt

    def create_legacy(self, owner, body):
        now = self.clock()
        record = self.legacy.insert(dict(appName=body.get("appName"), appId=self.uuid(),
                                         appSecret=self.secret(), userId=owner, webhookUrl=None,
                                         webhookSecret=self.secret(), webhookEvents=[], status="active",
                                         createdAt=now, updatedAt=now))
        return _view(record, LEGACY)

    def list_legacy(self, owner):
        return [_view(record, LEGACY) for record in self.legacy.list_owned(owner)]

    def update_legacy(self, owner, app_id, body):
        changes = {k: body[k] for k in ("webhookUrl", "webhookEvents") if body.get(k) is not None}
        changes["updatedAt"] = self.clock()
        return _view(self.legacy.update_owned(owner, app_id, changes), LEGACY)

    def rotate(self, owner, app_id):
        changes = dict(appSecret=self.secret(), updatedAt=self.clock())
        return _view(self.legacy.update_owned(owner, app_id, changes), LEGACY)

    def create_oauth(self, owner, body):
        client_id, secret = self.uuid(), self.uuid()
        hashed = self.bcrypt.hashpw(secret.encode(), self.bcrypt.gensalt(rounds=10, prefix=b"2a"))
        now = self.clock()
        fields = {k: body.get(k) for k in ("name", "description", "redirectUris", "scopes")}
        record = self.oauth.insert(dict(fields, developerId=owner, clientId=client_id,
                                        clientSecretHash=hashed.decode(), rateLimitTier="standard",
                                        status="active", createTime=now, updateTime=now))
        result = _view(record, OAUTH)
        result["appId"] = result.pop("id")
        return dict(result, clientSecret=secret)

    def list_oauth(self, owner):
        return [_view(record, OAUTH) for record in self.oauth.list_owned(owner)]
