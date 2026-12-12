from datetime import timedelta

from video_serverless.ports.oauth import OAuthAccessStore, OAuthStore


class OAuthError(ValueError):
    """Controller-level error whose message is part of the OAuth contract."""


class OAuthAccess:
    def __init__(self, store: OAuthAccessStore, clock):
        self.store = store
        self.clock = clock

    def _now(self):
        now = self.clock()
        return now.replace(microsecond=now.microsecond // 1000 * 1000)

    def validate_access_token(self, access_token):
        token = self.store.by_access(access_token)
        if token and token["expiresAt"] >= self._now():
            return token
        return None

    def _authenticate(self, authorization):
        if not authorization or not authorization.startswith("Bearer "):
            raise OAuthIdentityError(401, "Missing or invalid Authorization header")
        token = self.validate_access_token(authorization[7:])
        if token is None:
            raise OAuthIdentityError(401, "Invalid or expired access token")
        app = self.store.app_by_id(token["appId"])
        if not app or app.get("status") != "active":
            raise OAuthIdentityError(403, "OAuth application is not active")
        return token, app

    def application_id(self, authorization):
        _, app = self._authenticate(authorization)
        return str(app["_id"])

    def identity(self, authorization):
        token, app = self._authenticate(authorization)
        return dict(appId=token["appId"], clientId=app.get("clientId"), tier=app.get("rateLimitTier"),
                    userId=token.get("userId"), scopes=token.get("scopes"))


class OAuthTokens(OAuthAccess):
    store: OAuthStore

    def __init__(self, store: OAuthStore, clock, new_token, check_password):
        super().__init__(store, clock)
        self.new_token = new_token
        self.check_password = check_password

    def _pair(self):
        now = self._now()
        return dict(createTime=now, expiresAt=now + timedelta(hours=2),
                    accessToken=self.new_token(), refreshToken=self.new_token())

    def issue(self, client_id, secret):
        if client_id is None or secret is None:
            raise OAuthError("client_id and client_secret are required")
        app = self.store.client(client_id)
        if not app or app.get("status") != "active" or not self.check_password(
            secret.encode()[:72], app["clientSecretHash"].encode()
        ):
            raise OAuthError("Invalid client credentials")
        token = dict(self._pair(), appId=str(app["_id"]), userId=None, scopes=app.get("scopes"))
        self.store.insert(token)
        return self._response(token)

    def refresh(self, refresh_token):
        if refresh_token is None:
            raise OAuthError("refresh_token is required")
        token = self.store.rotate(refresh_token, self._pair())
        if token is None:
            raise ValueError("Invalid refresh token")
        return self._response(token)

    def revoke(self, access_token):
        self.store.revoke(access_token)

    def _response(self, token):
        scopes = token.get("scopes")
        return dict(accessToken=token["accessToken"], refreshToken=token["refreshToken"], tokenType="Bearer",
                    expiresIn=int((token["expiresAt"] - self._now()).total_seconds()),
                    scope=" ".join("null" if item is None else item for item in scopes) if scopes is not None else None)


class OAuthIdentityError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
