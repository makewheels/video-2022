"""User, video, comment, playlist and notification routes using the v1 OAuth contract."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from urllib.parse import unquote

from video_serverless.business.comment_reads import Comments
from video_serverless.business.comment_writes import CommentWrites
from video_serverless.business.notifications import Notifications
from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.business.openapi_users import OpenAPIUsers
from video_serverless.business.public_videos import PublicVideos
from video_serverless.business.rate_limit import application_key
from video_serverless.business.video_admin import VideoAdmin
from video_serverless.business.video_creation import CreationArgumentError, VideoCreation
from video_serverless.business.video_deletion import VideoDeletion, VideoDeletionFailed
from video_serverless.business.video_status import VideoStatusError, check_uploader
from video_serverless.comment_application import _row, comment_page
from video_serverless.comment_json import decode_openapi_comment
from video_serverless.http import Response
from video_serverless.notification_application import notification_page
from video_serverless.playback_json import _spring_object
from video_serverless.ports.playlists import Playlists
from video_serverless.ports.rate_limit import RateLimitDecision
from video_serverless.ports.video_creation import CreateVideo
from video_serverless.profile_json import _string as _dto_string
from video_serverless.public_video_application import _integer, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.upload_json import _validate
from video_serverless.user_application import UserBindingError, UserRequestError
from video_serverless.user_responses import _user
from video_serverless.video_admin_application import VIDEO_METADATA, video_entity
from video_serverless.video_responses import transcode_row, video_detail, video_rows

_PREFIX = "/api/v1/users/"
_VIDEOS = "/api/v1/videos"
_PLAYLISTS = "/api/v1/playlists"
_NOTIFICATIONS = "/api/v1/notifications"
_RATE_STATUS = "/api/v1/rateLimit/status"


def _video_route(path, uploads_enabled, completion_enabled):
    if path == _VIDEOS:
        return "", ""
    if not path.startswith(_VIDEOS + "/"):
        return None
    parts = [unquote(segment.partition(";")[0]) for segment in path[len(_VIDEOS) + 1:].split("/")]
    if len(parts) == 1 and parts[0]:
        return parts[0], ""
    if completion_enabled and len(parts) == 2 and parts[0] and parts[1] == "upload-complete":
        return tuple(parts)
    if uploads_enabled and len(parts) == 2 and parts[0] and parts[1] == "upload-credentials":
        return tuple(parts)
    if len(parts) == 2 and parts[0] and parts[1] in {"transcode", "play", "comments"}:
        return tuple(parts)
    return None


def _playlist_route(path):
    if path == _PLAYLISTS:
        return ("GET", "HEAD", "POST", "OPTIONS"), None, None
    if not path.startswith(_PLAYLISTS + "/"):
        return None
    parts = [unquote(segment.partition(";")[0]) for segment in path[len(_PLAYLISTS) + 1:].split("/")]
    if not parts[0]:
        return None
    if len(parts) == 1:
        return ("GET", "HEAD", "PATCH", "DELETE", "OPTIONS"), parts[0], None
    if parts[1] == "items":
        if len(parts) == 2:
            return ("POST", "OPTIONS"), parts[0], None
        if len(parts) == 3 and parts[2]:
            return ("DELETE", "OPTIONS"), parts[0], parts[2]
    return None


def _playlist_fields(body, content_type, names):
    mime = (content_type or "").partition(";")[0].strip().lower()
    if mime != "application/json" and not (mime.startswith("application/") and mime.endswith("+json")):
        raise UserBindingError("Playlist JSON content type is required")
    try:
        fields = dict.fromkeys(names)
        for name, value in _spring_object(body, content_type):
            if name in fields:
                fields[name] = _dto_string(value)
        return fields
    except (ValueError, RecursionError):
        raise UserBindingError("Playlist JSON binding failed") from None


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
    rate_status: Callable[[str, bool, datetime], RateLimitDecision]
    playlists: Playlists | None = None
    notifications: Notifications | None = None
    comment_delete_enabled: bool = False
    upload_credentials: Callable[[str, str], dict] | None = None
    upload_complete: Callable[[str], None] | None = None
    video_creation: VideoCreation | None = None
    video_patch: bool = False
    video_deletion: VideoDeletion | None = None

    def _video_route(self, path):
        return _video_route(path, self.upload_credentials is not None, self.upload_complete is not None)

    def _comment_id(self, path):
        parent, _, segment = path.rpartition("/")
        if self.comment_delete_enabled and parent == "/api/v1/comments":
            return unquote(segment.partition(";")[0]) or None
        return None

    def matches(self, path):
        parent, _, segment = path.rpartition("/")
        return ((parent + "/" == _PREFIX and bool(segment.partition(";")[0]))
                or self._video_route(path) is not None
                or self._comment_id(path) is not None
                or (self.playlists is not None and _playlist_route(path) is not None)
                or path == _RATE_STATUS or (self.notifications is not None and path == _NOTIFICATIONS))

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

    def _playlist(self, request, identity, playlist_id, item_video_id, body):
        method = request.method
        owner = identity["userId"]
        if method in {"GET", "HEAD"}:
            if playlist_id is not None:
                return _result(self.playlists.by_id(playlist_id=playlist_id, show=True))
            page = _integer(request, "page", 1)
            size = _integer(request, "size", 20)
            if owner is None:
                raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
            skip = ((page - 1) * size + 2**31) % 2**32 - 2**31
            return _result(self.playlists.page(owner=owner, skip=skip, limit=min(size, 100)))

        fields = {}
        if method in {"POST", "PATCH"}:
            names = ("videoId",) if method == "POST" and playlist_id is not None else ("title", "description")
            fields = _playlist_fields(body, request.first_header("Content-Type"), names)
        if owner is None:
            raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
        if self.users.public(user_id=owner) is None:
            raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + owner)
        if playlist_id is None:
            return _result(self.playlists.create(owner=owner, request=fields))

        fields["playlistId"] = playlist_id
        if method == "PATCH":
            return _result(self.playlists.mutate(action="updatePlaylist", owner=owner, request=fields))
        if method == "POST":
            fields.update(videoIdList=[fields.pop("videoId")], addMode="ADD_TO_BOTTOM")
            return _result(self.playlists.mutate(action="addPlaylistItem", owner=owner, request=fields,
                                                 reject_duplicates=True))
        action = "deletePlaylist"
        if item_video_id is not None:
            action = "deletePlaylistItem"
            fields.update(videoIdList=[item_video_id], deleteMode="VIDEO_ID_LIST")
        self.playlists.mutate(action=action, owner=owner, request=fields)
        return _result()

    def dispatch(self, request, body=b""):
        def handle(metadata, _identity):
            video_route = self._video_route(metadata.path)
            comment_id = self._comment_id(metadata.path)
            playlist_route = _playlist_route(metadata.path) if self.playlists is not None else None
            comments = video_route is not None and video_route[1] == "comments"
            collection = metadata.path == _VIDEOS and self.video_creation is not None
            methods = ("GET", "HEAD", "OPTIONS")
            if comments or collection:
                methods = ("GET", "HEAD", "POST", "OPTIONS")
            upload = video_route is not None and video_route[1] in {"upload-credentials", "upload-complete"}
            detail = video_route and video_route[0] and not video_route[1]
            if detail and self.video_patch:
                methods = ("GET", "HEAD", "PATCH", "OPTIONS")
            if detail and self.video_deletion is not None:
                methods = (*methods[:-1], "DELETE", "OPTIONS")
            if upload:
                methods = ("POST", "OPTIONS")
            if playlist_route is not None:
                methods = playlist_route[0]
            if comment_id is not None:
                methods = ("DELETE", "OPTIONS")
            if metadata.method not in methods:
                raise UserBindingError("Request method is not supported")
            try:
                identity = self.oauth.identity(metadata.first_header("Authorization"))
            except OAuthIdentityError as error:
                response = Response.json({"code": error.status, "message": str(error)}, error.status)
                return Response(response.status, response.body, {"Content-Type": "application/json;charset=UTF-8"})
            if metadata.method == "OPTIONS":
                return Response(200, b"", {"Allow": ",".join(methods), "Accept-Patch": ""})

            patch = detail and metadata.method == "PATCH"
            delete = detail and metadata.method == "DELETE"
            create = collection and metadata.method == "POST"
            if comment_id is not None or upload or patch or delete or create:
                user_id = identity["userId"]
                if user_id is None:
                    raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
                if self.users.public(user_id) is None:
                    raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + user_id)
                if create:
                    fields = _validate(_spring_object(body, metadata.first_header("Content-Type")), {
                        "rawFilename": "string", "size": "long", "videoType": "string", "ttl": "string",
                    })
                    # Java binds ttl but ordinary creation always uses permanent storage.
                    dto = CreateVideo(fields.get("videoType"), fields.get("rawFilename"), fields.get("size"))
                    try:
                        created = self.video_creation.create(user_id, dto)
                    except CreationArgumentError as error:
                        raise UserRequestError(21, "视频创建参数不合法", str(error)) from None
                    return _result({"videoId": created.video_id, "fileId": created.file_id,
                                    "watchId": created.watch_id, "watchUrl": created.watch_url,
                                    "shortUrl": created.watch_url})
                if delete:
                    try:
                        self.video_deletion.delete(video_route[0], user_id)
                    except VideoStatusError as error:
                        message = {22: "视频不存在", 23: "视频与上传者不匹配"}[error.code]
                        raise UserRequestError(error.code, message, error.detail) from None
                    except VideoDeletionFailed as error:
                        return _result({"failedStep": error.step.value}, code=1, message="删除视频失败")
                    return _result()
                if patch:
                    try:
                        fields = _validate(_spring_object(body, metadata.first_header("Content-Type")),
                                           VIDEO_METADATA)
                    except (ValueError, RecursionError, ArithmeticError):
                        raise UserBindingError("Video update binding failed") from None
                    fields.setdefault("title", None)
                    fields.setdefault("description", None)
                    try:
                        doc = self.video_admin.update(video_route[0], user_id, fields, watch_settings=False)
                    except VideoStatusError as error:
                        message = {1: "未知错误", 22: "视频不存在", 23: "视频与上传者不匹配"}[error.code]
                        raise UserRequestError(error.code, message, error.detail) from None
                    return _result(video_entity(doc))
                if upload:
                    video_id = video_route[0]
                    try:
                        video = self.video_admin.get(video_id)
                        check_uploader(video_id, video.get("uploaderId"), user_id)
                    except VideoStatusError as error:
                        message = {22: "视频不存在", 23: "视频与上传者不匹配"}[error.code]
                        raise UserRequestError(error.code, message, error.detail) from None
                    if video_route[1] == "upload-complete":
                        self.upload_complete(video_id)
                        return _result()
                    if not video.get("rawFileId"):
                        raise UserRequestError(31, "文件不存在")
                    return _result(self.upload_credentials(user_id, video["rawFileId"]))
                result = self.comment_commands.delete(user_id, comment_id)
                if result.error_message is not None:
                    return _result(code=1, message=result.error_message)
                return _result()

            if metadata.path == _RATE_STATUS:
                key = application_key(metadata, identity["clientId"])
                status = self.rate_status(key if key is not None else metadata.remote_addr,
                                          key is not None, self.oauth.clock())
                return _result(dict(allowed=True, minuteLimit=status.minute_limit,
                                    minuteRemaining=status.minute_remaining, resetTime=status.reset,
                                    dayLimit=status.day_limit, dayRemaining=status.day_remaining,
                                    retryAfter=status.retry_after))

            if self.notifications is not None and metadata.path == _NOTIFICATIONS:
                page = _integer(metadata, "page", 0)
                size = _integer(metadata, "size", 20)
                user_id = identity["userId"]
                if user_id is None:
                    raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
                if self.users.public(user_id=user_id) is None:
                    raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + user_id)
                result = self.notifications.page(user_id=user_id, page=page, page_size=size)
                return _result(notification_page(result))

            if playlist_route is not None:
                return self._playlist(metadata, identity, playlist_route[1], playlist_route[2], body)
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
