import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def _segment(value):
    return _encode(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _decode(segment):
    return json.loads(base64.b64decode(segment + b"=" * (-len(segment) % 4), altchars=b"-_", validate=True))


@dataclass(frozen=True)
class AccountTokens:
    key: bytes = field(repr=False)

    def __post_init__(self):
        if not self.key:
            raise ValueError("Missing developer JWT secret")

    def _signature(self, content):
        return _encode(hmac.digest(self.key, content, hashlib.sha256))

    def issue(self, developer, now):
        claims = {"developerId": developer.id, "email": developer.email, "iat": now, "exp": now + 86400}
        content = _segment({"typ": "JWT", "alg": "HS256"}) + b"." + _segment(claims)
        return (content + b"." + self._signature(content)).decode("ascii")

    def identity(self, authorization, now):
        if not authorization.startswith("Bearer "):
            return None
        try:
            header, payload, signature = authorization[7:].encode("ascii").split(b".")
            if not hmac.compare_digest(self._signature(header + b"." + payload), signature):
                return None
            if _decode(header)["alg"] != "HS256":
                return None
            claims = _decode(payload)
            if any(type(claims[k]) is not int for k in ("iat", "exp")):
                return None
            if claims["iat"] > now or claims["exp"] <= now or claims.get("nbf", now) > now:
                return None
            identity = claims["developerId"]
            return identity if isinstance(identity, str) else None
        except (ValueError, KeyError, TypeError, RecursionError):
            return None
