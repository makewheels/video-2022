"""Spring generic JSONObject binding followed by Java value.toString access, not Fastjson exit parsing."""

from video_serverless.java_numbers import double_text
from video_serverless.playback_json import _spring_object
from video_serverless.profile_json import _Number, _Object, _string


def _java_value(value):
    if value is None:
        return "null"
    if isinstance(value, _Number):
        return double_text(float(value)) if any(char in value for char in ".eE") else str(int(value))
    if isinstance(value, _Object):
        return "{" + ", ".join(name + "=" + _java_value(item) for name, item in dict(value).items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_java_value(item) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def decode_comment(body, content_type):
    fields = dict(_spring_object(body, content_type))
    return tuple(None if fields.get(name) is None else _java_value(fields[name])
                 for name in ("videoId", "content", "parentId"))


def decode_openapi_comment(body, content_type):
    media_type = (content_type or "").partition(";")[0].strip().lower()
    if media_type != "application/json" and not (
        media_type.startswith("application/") and media_type.endswith("+json")
    ):
        raise ValueError("Comment DTO requires a JSON body")
    fields = {name: _string(value) for name, value in _spring_object(body, content_type)
              if name in {"content", "parentId"}}
    return fields.get("content"), fields.get("parentId")
