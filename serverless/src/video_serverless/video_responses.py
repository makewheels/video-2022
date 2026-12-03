"""Shared legacy VideoVO encoding for public listing and search."""

from datetime import UTC, datetime

from video_serverless.http import Response


def _date(value):
    return None if value is None else value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def video_rows(cards):
    rows = []
    for card in cards:
        video = card.source
        rows.append({
            "id": video.id, "userId": None, "watchCount": video.watch_count, "duration": video.duration,
            "coverUrl": card.cover_url, "watchId": video.watch_id, "watchUrl": video.watch_url,
            "shortUrl": video.short_url, "title": video.title, "description": video.description,
            "type": None, "status": video.status, "visibility": video.visibility,
            "tags": None if video.tags is None else list(video.tags), "category": video.category,
            "uploaderName": card.uploader_name, "uploaderAvatarUrl": card.uploader_avatar_url,
            "uploaderId": card.uploader_id, "createTime": _date(video.create_time),
            "createTimeString": card.create_time_string, "youtubePublishTime": None,
            "youtubePublishTimeString": card.youtube_publish_time_string,
        })
    return rows


def video_detail(doc, signed_cover, display_date):
    watch = doc.get("watch") or {}
    published = (doc.get("youTube") or {}).get("publishTime") if doc.get("videoType") == "YOUTUBE" else None
    return {"id": doc["_id"], "userId": doc.get("uploaderId"), "type": doc.get("videoType"),
            "title": doc.get("title"), "description": doc.get("description"), "category": doc.get("category"),
            "status": doc.get("status", "CREATED"), "visibility": doc.get("visibility"),
            "tags": doc.get("tags", []), "watchCount": watch.get("watchCount", 0),
            **{key: watch.get(key) for key in ("watchId", "watchUrl", "shortUrl")},
            "duration": (doc.get("mediaInfo") or {}).get("duration"),
            "coverUrl": signed_cover(doc.get("coverId")),
            "createTime": _date(doc.get("createTime")), "createTimeString": display_date(doc.get("createTime")),
            "youtubePublishTime": _date(published), "youtubePublishTimeString": display_date(published),
            "uploaderName": None, "uploaderAvatarUrl": None, "uploaderId": None}


def _json_value(value):
    if isinstance(value, datetime):
        return _date(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


_TRANSCODE_FIELDS = (
    "userId", "videoId", "jobId", "provider", "createTime", "finishTime", "status", "resolution", "width", "height",
    "averageBitrate", "maxBitrate", "sourceKey", "m3u8Key", "result", "m3u8Content", "tsFileIds", "taskId",
    "currentProvider", "fallbackCount", "errorMessage", "actualWidth", "actualHeight", "actualFrameRate",
    "actualDynamicRange", "actualCodecs",
)
_TRANSCODE_TERMINAL = {
    "ALIYUN_MPS_TRANSCODE": {"TranscodeSuccess", "TranscodeFail", "TranscodeCancelled"},
    "ALIYUN_CLOUD_FUNCTION_TRANSCODE": {"FINISHED"},
    "ALIYUN_CLOUD_FUNCTION_TRANSCODE_GPU": {"FINISHED", "FAILED"},
    "ALIYUN_CLOUD_FUNCTION_TRANSCODE_CPU": {"FINISHED", "FAILED"},
    "LOCAL_TRANSCODE": {"FINISHED"},
}


def transcode_row(doc):
    provider = doc.get("currentProvider")
    if provider is None:
        provider = doc.get("provider")
    status = doc.get("status")
    finished = status in _TRANSCODE_TERMINAL.get(provider, ())
    return {"id": doc["_id"], **{key: _json_value(doc.get(key)) for key in _TRANSCODE_FIELDS},
            "activeProvider": provider, "finishStatus": finished,
            "successStatus": finished and status in {"FINISHED", "TranscodeSuccess"}}


def video_result(data):
    response = Response.json({"code": 0, "message": "success", "data": data})
    return Response(response.status, response.body, {"Content-Type": "application/json"})
