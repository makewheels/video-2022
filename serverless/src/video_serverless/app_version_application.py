"""Public version checks and API-key authenticated release publication."""

import hmac
import json
from dataclasses import dataclass, field, replace

from video_serverless.business.app_versions import AppVersions
from video_serverless.http import Response
from video_serverless.public_video_application import _integer, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.video_responses import _date, video_result

CHECK = "/app/checkUpdate"
PUBLISH = "/app/publishVersion"
METHODS = {CHECK: "GET", PUBLISH: "POST"}
KEY_HEADER = "X-Admin-Api-Key"


def _release_fields(body):
    data = json.loads(body)
    fields = {}
    for key, kind in (("platform", str), ("versionCode", int), ("versionName", str),
                      ("versionInfo", str), ("downloadUrl", str), ("isForceUpdate", bool),
                      ("minSupportedVersionCode", int)):
        value = data.get(key)
        if value is not None and (type(value) is not kind or
                                  (kind is int and not -(2**31) <= value < 2**31)):
            raise ValueError("Invalid release field")
        fields[key] = value
    return fields


@dataclass(frozen=True)
class AppVersionApplication:
    versions: AppVersions
    cycle: RequestCycle
    admin_key: str = field(repr=False)

    def dispatch(self, request, body=b""):
        if request.path == PUBLISH:
            supplied = request.first_header(KEY_HEADER) or ""
            if not self.admin_key or not hmac.compare_digest(self.admin_key.encode(), supplied.encode()):
                message = "鉴权失败" if self.admin_key else "管理接口未配置密钥"
                return CycleResult(Response.json({"code": 403, "message": message}, 403), "not_started")
        request = replace(request, headers=tuple((k, v) for k, v in request.headers if k.lower() != KEY_HEADER.lower()))

        def handle(metadata, identity):
            if metadata.path == CHECK and metadata.method in {"GET", "HEAD"}:
                platform = _string(metadata, "platform")
                if platform is None:
                    raise ValueError("Missing platform")
                version = _integer(metadata, "versionCode") if metadata.first_parameter("versionCode") else None
                return video_result(self.versions.check(platform, version))
            if metadata.path == PUBLISH and metadata.method == "POST":
                release = self.versions.publish(_release_fields(body))
                return video_result({**release, "createTime": _date(release["createTime"]),
                                     "updateTime": _date(release["updateTime"])})
            if metadata.method == "OPTIONS":
                allow = "GET,HEAD,OPTIONS" if metadata.path == CHECK else "POST,OPTIONS"
                return Response(200, b"", {"Allow": allow, "Accept-Patch": ""})
            raise ValueError("Request method is not supported")

        return self.cycle.run(request, handle)
