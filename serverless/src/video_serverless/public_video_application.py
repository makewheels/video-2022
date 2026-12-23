"""Explicit public-list HTTP capability, sharing the established request lifecycle."""

import re
from dataclasses import dataclass

from video_serverless.business.public_videos import PublicVideos
from video_serverless.http import Response
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.request_cycle import CycleResult, RequestCycle, unknown_error_response
from video_serverless.video_responses import video_result, video_rows

MY_VIDEOS = "/video/getMyVideoList"


def _string(request, name):
    # Spring joins repeated String @RequestParam values; numeric parameters still use the first value.
    values = [value for key, value in request.parameters if key == name]
    return ",".join(values) if values else None


def _integer(request, name, default=None, *, bits=32):
    value = request.first_parameter(name)
    if default is not None and (value is None or value == ""):
        return default
    if value is None:
        raise ValueError("Required pagination parameter is missing")
    # Verified against Spring NumberUtils7.0.5, not FastAPI's default integer parsing.
    value = "".join(char for char in value if not (char.isspace() and char not in "\x85\u00a0\u2007\u202f"))
    negative = value.startswith("-")
    unsigned = value[1:] if negative else value
    if unsigned.startswith(("0x", "0X", "#")):
        digits = unsigned[1:] if unsigned.startswith("#") else unsigned[2:]
        if not re.fullmatch(r"[0-9a-fA-F]+", digits):
            raise ValueError("Pagination parameter is not an integer")
        number = int(digits, 16) * (-1 if negative else 1)
    else:
        if not re.fullmatch(r"[+-]?\d+", value):
            raise ValueError("Pagination parameter is not an integer")
        number = int(value)
    if not -(2**(bits - 1)) <= number < 2**(bits - 1):
        raise ValueError("Pagination parameter is outside the supported integer range")
    return number


@dataclass(frozen=True)
class PublicVideoList:
    videos: PublicVideos

    def list_response(self, metadata: RequestMetadata) -> Response:
        page = self.videos.page(_integer(metadata, "skip"), _integer(metadata, "limit"),
                                _string(metadata, "keyword"))
        return video_result({"list": video_rows(page.videos), "total": page.total})


class PreviewApplication(PublicVideoList):
    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        # The ordinary cycle persists both request and exception journals.
        if request.method != "GET" or request.path != "/video/getPublicVideoList":
            return CycleResult(Response.text("Read-only preview", 403), "not_started")
        try:
            response = self.list_response(request)
        except Exception as error:
            response = unknown_error_response(error)
        return CycleResult(response, "not_started")


@dataclass(frozen=True)
class PublicVideoApplication(PublicVideoList):
    cycle: RequestCycle
    my_videos: bool = False

    def matches(self, path):
        return path == "/video/getPublicVideoList" or (self.my_videos and path == MY_VIDEOS)

    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        if not self.matches(request.path):
            return CycleResult(Response.json({"message": "Video route not found"}, 404), "not_started")

        def handle(metadata, identity):
            if metadata.method not in {"GET", "HEAD"}:
                raise ValueError("Request method is not supported")
            if metadata.path == MY_VIDEOS:
                page = self.videos.owned_page(identity.user_id, _integer(metadata, "skip"),
                                              _integer(metadata, "limit"), _string(metadata, "keyword"))
                return video_result({"list": video_rows(page.videos), "total": page.total})
            return self.list_response(metadata)

        return self.cycle.run(request, handle, protected=request.path == MY_VIDEOS)
