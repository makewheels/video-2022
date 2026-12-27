"""Optional metadata, watch settings and deletion endpoints from VideoController."""

from dataclasses import dataclass
from typing import Callable

from video_serverless.business.video_admin import VideoAdmin
from video_serverless.business.video_deletion import VideoDeletion, VideoDeletionFailed
from video_serverless.business.video_status import VideoStatusError
from video_serverless.playback_json import _spring_object
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.upload_json import _VIDEO, _validate
from video_serverless.user_application import UserBindingError, UserRequestError, _parameter
from video_serverless.user_responses import _payload
from video_serverless.video_responses import _json_value, video_detail, video_result

DETAIL = "/video/getVideoDetail"
INFO = "/video/updateInfo"
SETTINGS = "/video/updateWatchSettings"
DELETE = "/video/delete"
RAW_DOWNLOAD = "/video/getRawFileDownloadUrl"
METHODS = {RAW_DOWNLOAD: "GET", DETAIL: "GET", INFO: "POST", SETTINGS: "POST", DELETE: "GET"}
VIDEO_METADATA = {key: _VIDEO[key] for key in ("title", "description", "visibility", "tags", "category")}
_INFO = {"id": _VIDEO["id"], **VIDEO_METADATA}
_SETTINGS = {"videoId": "string", "showWatchCount": "bool", "showUploadTime": "bool"}
_DEFAULTS = {"status": "CREATED", "provider": "ALIYUN_OSS", "tags": [], "mediaInfo": {}, "youTube": {},
             "watch": {"watchCount": 0, "showUploadTime": True, "showWatchCount": True},
             "storageStatus": {"permanent": True, "rawFileDeleted": False, "transcodeFilesDeleted": False},
             "link": {"hasLink": False}}


def _entity(doc, schema, defaults):
    result = {}
    for key, kind in schema.items():
        default = defaults.get(key)
        value = doc.get(key, default)
        if isinstance(kind, dict) and value is not None:
            value = _entity(value, kind, default or {})
        result[key] = _json_value(value)
    return result


def video_entity(doc):
    return _entity({**doc, "id": doc["_id"]}, _VIDEO, _DEFAULTS)


@dataclass(frozen=True)
class VideoAdminApplication:
    admin: VideoAdmin
    cycle: RequestCycle
    signed_cover: Callable[[str | None], str | None]
    display_date: Callable
    deletion: VideoDeletion | None = None

    management: bool = True
    raw_download: Callable[[str], str] | None = None
    detail: bool = False

    def matches(self, path: str) -> bool:
        if path == DETAIL and (self.management or self.detail):
            return True
        if path == RAW_DOWNLOAD:
            return self.raw_download is not None
        return self.management and path in METHODS and (path != DELETE or self.deletion is not None)

    def dispatch(self, request, body=b""):
        detail = request.path == DETAIL
        if request.method != METHODS[request.path] and not (detail and request.method == "HEAD"):
            return CycleResult(self.cycle.error_response(UserBindingError("Request method is not supported")),
                               "not_started")

        def handle(metadata, identity):
            try:
                if metadata.path == RAW_DOWNLOAD:
                    doc = self.admin.owned(_parameter(metadata, "videoId"), identity.user_id)
                    return video_result({"url": self.raw_download(doc.get("rawFileId"))})
                if detail:
                    doc = self.admin.detail(_parameter(metadata, "videoId"), identity.user_id)
                    return video_result(video_detail(doc, self.signed_cover, self.display_date))
                if metadata.path == DELETE:
                    self.deletion.delete(_parameter(metadata, "videoId"), identity.user_id)
                    return video_result(None)
                settings = metadata.path == SETTINGS
                try:
                    fields = _validate(_spring_object(body, metadata.first_header("Content-Type")),
                                       _SETTINGS if settings else _INFO)
                except (ValueError, RecursionError, ArithmeticError):
                    raise UserBindingError("Video update binding failed") from None
                video_id = fields.get("videoId" if settings else "id")
                if video_id is None:
                    raise VideoStatusError(22, "视频不存在, videoId = null")
                doc = self.admin.update(video_id, identity.user_id, fields, watch_settings=settings)
                return video_result(None if settings else video_entity(doc))
            except VideoStatusError as error:
                message = {1: "未知错误", 22: "视频不存在", 23: "视频与上传者不匹配", 31: "文件不存在"}[error.code]
                raise UserRequestError(error.code, message, error.detail) from None
            except VideoDeletionFailed as error:
                return _payload({"failedStep": error.step.value}, 1, "删除视频失败")

        return self.cycle.run(request, handle, protected=not detail)
