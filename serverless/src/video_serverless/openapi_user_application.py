"""User resources authenticated by the v1 OAuth interceptor contract."""

import json
from dataclasses import dataclass
from urllib.parse import unquote

from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.business.openapi_users import OpenAPIUsers
from video_serverless.http import Response
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError
from video_serverless.user_responses import _user

_PREFIX = "/api/v1/users/"


def _result(data=None, *, code=0, message="success"):
    # ASCII JSON also preserves a surrogate code unit if Java's substring splits a pair.
    body = json.dumps({"code": code, "message": message, "data": data}, separators=(",", ":")).encode("ascii")
    return Response(200, body, {"Content-Type": "application/json"})


@dataclass(frozen=True)
class OpenAPIUserApplication:
    users: OpenAPIUsers
    oauth: OAuthAccess
    cycle: RequestCycle

    def matches(self, path):
        parent, _, segment = path.rpartition("/")
        return parent + "/" == _PREFIX and bool(segment.partition(";")[0])

    def dispatch(self, request):
        def handle(metadata, _identity):
            if metadata.method not in {"GET", "HEAD", "OPTIONS"}:
                raise UserBindingError("Request method is not supported")
            try:
                identity = self.oauth.identity(metadata.first_header("Authorization"))
            except OAuthIdentityError as error:
                response = Response.json({"code": error.status, "message": str(error)}, error.status)
                return Response(response.status, response.body, {"Content-Type": "application/json;charset=UTF-8"})
            if metadata.method == "OPTIONS":
                return Response(200, b"", {"Allow": "GET,HEAD,OPTIONS", "Accept-Patch": ""})

            user_id = unquote(metadata.path[len(_PREFIX):].partition(";")[0])
            if user_id == "me":
                if identity["userId"] is None:
                    return _result(code=15, message="用户未登录")
                user = self.users.current(identity["userId"])
                return _result(_user(user)) if user is not None else _result(code=14, message="用户不存在")

            user = self.users.public(user_id)
            if user is None:
                return _result(code=14, message="用户不存在")
            return _result({"id": user.id, "nickname": user.nickname, "avatarUrl": user.avatar_url,
                            "bannerUrl": user.banner_url, "bio": user.bio,
                            "subscriberCount": user.subscriber_count, "videoCount": user.video_count})

        result = self.cycle.run(request, handle)
        if request.method == "HEAD":
            response = result.response
            return CycleResult(Response(response.status, b"", response.headers), result.journal_status)
        return result
