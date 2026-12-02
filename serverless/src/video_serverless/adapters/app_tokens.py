"""Compact JWS used by DeveloperTokenService (JJWT)."""

import base64
import hmac
import json
import re
from datetime import UTC, datetime

from video_serverless.adapters.developer_tokens import _encode, _segment


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JWT member")
    return result


def _read(segment):
    if not re.fullmatch(rb"[A-Za-z0-9_-]+", segment):
        raise ValueError("Invalid compact encoding")
    raw = base64.urlsafe_b64decode(segment + b"=" * (-len(segment) % 4))
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_object)


def _date(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class AppTokens:
    def __init__(self, secret):
        if not secret:
            raise ValueError("Missing developer JWT secret")
        self._key = secret.encode("utf-8").ljust(32, b"\0")
        bits = 512 if len(self._key) >= 64 else 384 if len(self._key) >= 48 else 256
        self._algorithm = f"HS{bits}"
        self._digest = f"sha{bits}"

    def _signature(self, content):
        return _encode(hmac.digest(self._key, content, self._digest))

    def issue(self, app_id, user_id, now):
        claims = dict(appId=app_id, userId=user_id, iat=now, exp=now + 86400)
        content = _segment({"alg": self._algorithm}) + b"." + _segment(claims)
        return (content + b"." + self._signature(content)).decode("ascii")

    def verify(self, token, now):
        if not isinstance(token, str):
            return None
        try:
            header, payload, signature = token.encode("ascii").split(b".")
            if not hmac.compare_digest(self._signature(header + b"." + payload), signature):
                return None
            if _read(header) != {"alg": self._algorithm}:
                return None
            claims = _read(payload)
            if not isinstance(claims, dict) or claims.keys() - {"appId", "userId", "iat", "exp", "nbf"}:
                return None
            if any(not isinstance(claims[key], str) or not claims[key] for key in ("appId", "userId")):
                return None
            if any(type(claims[key]) is not int for key in ("iat", "exp")):
                return None
            if now >= claims["exp"]:
                return None
            if "nbf" in claims and (type(claims["nbf"]) is not int or now < claims["nbf"]):
                return None
            return dict(appId=claims["appId"], userId=claims["userId"], iat=_date(claims["iat"]),
                        exp=_date(claims["exp"]), valid=True)
        except (ValueError, KeyError, OverflowError, OSError, RecursionError):
            return None
