"""Explicit public comment reads using the old parameter binding and synchronous request cycle."""

from dataclasses import dataclass
from datetime import UTC, datetime

from video_serverless.business.comment_reads import CommentPage, CommentReadError, Comments
from video_serverless.http import Response
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.public_video_application import _integer, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, UserRequestError, _parameter

COMMENT_READ_METHODS = dict.fromkeys(("/comment/getByVideoId", "/comment/getReplies", "/comment/getCount"), "GET")


def _row(comment):
    row = {}
    for name, value in comment.items():
        if isinstance(value, datetime):
            value = value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        row[name] = value
    return row


def comment_page(result: CommentPage) -> dict:
    return {"list": [_row(row) for row in result.content], "total": result.total,
            "totalPages": result.total_pages, "currentPage": result.current_page, "pageSize": result.page_size}


def _request_param_name(request: RequestMetadata, name: str) -> str:
    # Spring MVC tries the bracketed name only if the plain name is absent.
    return name if request.first_parameter(name) is not None else name + "[]"


@dataclass(frozen=True)
class CommentReadApplication:
    comments: Comments
    cycle: RequestCycle

    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        if request.path not in COMMENT_READ_METHODS:
            return CycleResult(Response.json({"message": "Comment route not found"}, 404), "not_started")
        if request.method not in {"GET", "HEAD"}:
            return CycleResult(self.cycle.error_response(UserBindingError("Request method is not supported")),
                               "not_started")

        def handle(metadata, identity):
            try:
                if metadata.path == "/comment/getByVideoId":
                    video_id = _parameter(metadata, _request_param_name(metadata, "videoId"), join_repeated=True)
                    page = _integer(metadata, _request_param_name(metadata, "page"), default=0)
                    size = _integer(metadata, _request_param_name(metadata, "pageSize"), default=20)
                    sort_by = _string(metadata, _request_param_name(metadata, "sortBy")) or "createTime"
                    result = self.comments.page(video_id=video_id, page=page, page_size=size, sort_by=sort_by)
                    data = comment_page(result)
                elif metadata.path == "/comment/getReplies":
                    parent_id = _parameter(metadata, _request_param_name(metadata, "parentId"), join_repeated=True)
                    skip = _integer(metadata, _request_param_name(metadata, "skip"), default=0)
                    limit = _integer(metadata, _request_param_name(metadata, "limit"), default=20)
                    result = self.comments.replies(parent_id=parent_id, skip=skip, limit=limit)
                    data = [_row(row) for row in result]
                else:
                    video_id = _parameter(metadata, _request_param_name(metadata, "videoId"), join_repeated=True)
                    data = {"count": self.comments.count(video_id=video_id)}
            except CommentReadError as error:
                raise UserRequestError(22, "视频不存在", str(error)) from None
            response = Response.json({"code": 0, "message": "success", "data": data})
            return Response(response.status, response.body, {"Content-Type": "application/json"})

        return self.cycle.run(request, handle)
