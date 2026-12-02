"""Optional share creation and public short-link redirects."""

from dataclasses import dataclass

from video_serverless.business.share_links import ShareLinks
from video_serverless.comment_application import _row
from video_serverless.http import Response
from video_serverless.request_cycle import RequestCycle
from video_serverless.user_application import UserBindingError, _parameter

CREATE = "/share/create"
STATS = "/share/stats"
PREFIXES = ("/share/s/", "/s/")


@dataclass(frozen=True)
class ShareApplication:
    links: ShareLinks
    cycle: RequestCycle

    def matches(self, path):
        return path in {CREATE, STATS} or path.startswith(PREFIXES)

    def dispatch(self, request, body=b""):
        def handle(metadata, identity):
            if metadata.method not in {"GET", "HEAD"}:
                raise UserBindingError("Request method is not supported")
            if metadata.path not in {CREATE, STATS}:
                prefix = next((p for p in PREFIXES if metadata.path.startswith(p)), "")
                code = metadata.path[len(prefix):]
                location = None
                if prefix and code and "/" not in code:
                    location = self.links.resolve(code, metadata.first_header("Referer"))
                return Response(302, b"", {"Location": location}) if location else Response(404, b"", {})
            if metadata.path == STATS:
                row = self.links.stats(_parameter(metadata, "shortCode"))
                error = (1, "分享链接不存在")
            else:
                row = self.links.create(_parameter(metadata, "videoId"), identity.user_id)
                error = (22, "视频不存在")
            if row is None:
                payload = {"code": error[0], "message": error[1], "data": None}
            else:
                data = {key: row.get(key) for key in
                        ("videoId", "shortCode", "createdBy", "lastReferrer", "createTime")}
                data.update(id=str(row["_id"]), clickCount=row.get("clickCount", 0))
                payload = {"code": 0, "message": "success", "data": _row(data)}
            return Response(200, Response.json(payload).body, {"Content-Type": "application/json"})

        return self.cycle.run(request, handle)
