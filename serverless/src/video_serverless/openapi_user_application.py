"""User, video and comment routes authenticated by the v1 OAuth interceptor contract."""

import json
from dataclasses import dataclass
from typing import Callable
from urllib.parse import unquote

from video_serverless.business.comment_reads import Comments
from video_serverless.business.comment_writes import CommentWrites
from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.business.openapi_users import OpenAPIUsers
from video_serverless.business.public_videos import PublicVideos
from video_serverless.business.video_admin import VideoAdmin
from video_serverless.business.video_status import VideoStatusError
from video_serverless.comment_application import _row, comment_page
from video_serverless.comment_json import decode_openapi_comment
from video_serverless.http import Response
from video_serverless.public_video_application import _integer, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, UserRequestError
from video_serverless.user_responses import _user
from video_serverless.video_responses import transcode_row, video_detail, video_rows

_PREFIX = "/api/v1/users/"
_VIDEOS = "/api/v1/videos"


def _video_route(path):
    if path == _VIDEOS:
        return "", ""
    if not path.startswith(_VIDEOS + "/"):
        return None
    parts = [unquote(segment.partition(";")[0]) for segment in path[len(_VIDEOS) + 1:].split("/")]
    if len(parts) == 1 and parts[0]:
        return parts[0], ""
    if len(parts) == 2 and parts[0] and parts[1] in {"transcode", "play", "comments"}:
        return tuple(parts)
    return None


def _result(data=None, *, code=0, message="success"):
    # ASCII JSON also preserves a surrogate code unit if Java's substring splits a pair.
    body = json.dumps({"code": code, "message": message, "data": data}, separators=(",", ":")).encode("ascii")
    return Response(200, body, {"Content-Type": "application/json"})


@dataclass(frozen=True)
class OpenAPIUserApplication:
    users: OpenAPIUsers
    oauth: OAuthAccess
    cycle: RequestCycle
    videos: PublicVideos
    video_admin: VideoAdmin
    signed_cover: Callable[[str | None], str | None]
    comment_queries: Comments
    comment_commands: CommentWrites

    def matches(self, path):
        parent, _, segment = path.rpartition("/")
        return (parent + "/" == _PREFIX and bool(segment.partition(";")[0])) or _video_route(path) is not None

    def _video(self, request, identity, video_id, resource):
        if not video_id:
            page = _integer(request, "page", 1)
            size = _integer(request, "size", 20)
            user_id = identity["userId"]
            if user_id is None:
                return _result(code=15, message="用户未登录")
            if self.users.public(user_id) is None:
                raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + user_id)
            # Java computes the int offset with the requested size before capping the query limit.
            skip = ((page - 1) * size + 2**31) % 2**32 - 2**31
            result = self.videos.owned_page(user_id, skip, min(size, 100))
            return _result({"list": video_rows(result.videos), "total": result.total})

        # Java's by-ID routes only require an active OAuth application.
        try:
            if resource == "transcode":
                return _result([transcode_row(doc) for doc in self.video_admin.transcodes(video_id)])
            doc = self.video_admin.get(video_id)
        except VideoStatusError as error:
            raise UserRequestError(error.code, "视频不存在", error.detail) from None
        if resource == "play":
            data = {"videoId": doc["_id"], "status": doc.get("status", "CREATED")}
            watch = doc.get("watch", {})
            if watch is not None:
                data.update({key: watch.get(key) for key in ("watchUrl", "shortUrl", "watchId")})
            return _result(data)
        if any(key in doc and doc[key] is None for key in ("watch", "mediaInfo")) or (
            doc.get("videoType") == "YOUTUBE" and "youTube" in doc and doc["youTube"] is None
        ):
            raise ValueError("Video detail contains a null nested object")
        return _result(video_detail(doc, self.signed_cover, self.videos.display_date))

    def _comments(self, request, identity, video_id, body):
        user_id = identity["userId"]
        try:
            if request.method != "POST":
                page = _integer(request, "page", 0)
                size = _integer(request, "pageSize", 20)
                sort_by = _string(request, "sortBy") or "createTime"
                return _result(comment_page(self.comment_queries.visible_page(video_id, page, size, sort_by, user_id)))

            content, parent_id = decode_openapi_comment(body, request.first_header("Content-Type"))
            if user_id is None:
                raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
            user = self.users.public(user_id)
            if user is None:
                raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + user_id)
            result = self.comment_commands.add(user, video_id, content, parent_id, enforce_visibility=True)
            if result.error_message is not None:
                return _result(code=1, message=result.error_message)
            return _result(_row(result.data))
        except VideoStatusError as error:
            message = "视频不存在" if error.code == 22 else error.detail
            raise UserRequestError(error.code, message, error.detail) from None

    def dispatch(self, request, body=b""):
        def handle(metadata, _identity):
            video_route = _video_route(metadata.path)
            comments = video_route is not None and video_route[1] == "comments"
            methods = ("GET", "HEAD", "POST", "OPTIONS") if comments else ("GET", "HEAD", "OPTIONS")
            if metadata.method not in methods:
                raise UserBindingError("Request method is not supported")
            try:
                identity = self.oauth.identity(metadata.first_header("Authorization"))
            except OAuthIdentityError as error:
                response = Response.json({"code": error.status, "message": str(error)}, error.status)
                return Response(response.status, response.body, {"Content-Type": "application/json;charset=UTF-8"})
            if metadata.method == "OPTIONS":
                return Response(200, b"", {"Allow": ",".join(methods), "Accept-Patch": ""})

            if comments:
                return self._comments(metadata, identity, video_route[0], body)
            if video_route is not None:
                return self._video(metadata, identity, *video_route)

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
