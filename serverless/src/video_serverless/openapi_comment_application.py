"""OAuth-protected v1 comment reads and writes."""

import re
from dataclasses import dataclass, replace

from video_serverless.business.comment_reads import CommentReadError, Comments, PrivateCommentVideo
from video_serverless.business.comment_writes import CommentWrites
from video_serverless.business.oauth import OAuthAccess, OAuthIdentityError
from video_serverless.comment_application import _page_data, _row
from video_serverless.comment_json import decode_openapi_comment
from video_serverless.http import Response
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.public_video_application import _integer, _string
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, UserRequestError
from video_serverless.user_responses import _payload

_PATH = re.compile(r"/api/v1/videos/([^/]+)/comments")


@dataclass(frozen=True)
class OpenApiCommentApplication:
    oauth: OAuthAccess
    cycle: RequestCycle
    reads: Comments | None
    writes: CommentWrites | None

    def dispatch(self, request: RequestMetadata, body: bytes) -> CycleResult | None:
        match = _PATH.fullmatch(request.path)
        if match is None:
            return None
        method = request.method
        if (method in {"GET", "HEAD"} and self.reads is None) or (method == "POST" and self.writes is None):
            return None
        video_id = match[1]
        try:
            oauth = self.oauth.identity(request.first_header("Authorization"))
        except OAuthIdentityError as error:
            response = Response.json({"code": error.status, "message": str(error)}, error.status).with_headers(
                {"Content-Type": "application/json;charset=UTF-8"})
            return CycleResult(replace(response, body=b"") if method == "HEAD" else response, "not_started")
        except Exception as error:
            response = self.cycle.error_response(error)
            return CycleResult(replace(response, body=b"") if method == "HEAD" else response, "not_started")

        def handle(metadata, _identity):
            try:
                user_id = oauth["userId"]
                if method in {"GET", "HEAD"} and self.reads is not None:
                    page = self.reads.page_visible(video_id, user_id, _integer(metadata, "page", 0),
                                                   _integer(metadata, "pageSize", 20),
                                                   _string(metadata, "sortBy") or "createTime")
                    return _payload(_page_data(page))
                if method == "POST" and self.writes is not None:
                    content, parent_id = decode_openapi_comment(body, metadata.first_header("Content-Type"))
                    if user_id is None:
                        raise UserRequestError(15, "用户未登录", "OAuth token 未关联用户")
                    user = self.cycle.identities.users.find_by_id(user_id)
                    if user is None:
                        raise UserRequestError(14, "用户不存在", "用户不存在, userId = " + user_id)
                    result = self.writes.add_visible(user, video_id, content, parent_id)
                    if result.error_message is not None:
                        return _payload(None, 1, result.error_message)
                    return _payload(_row(result.data))
                if method == "OPTIONS":
                    methods = (["GET", "HEAD"] if self.reads is not None else []) + (
                        ["POST"] if self.writes is not None else [])
                    return Response(200, b"", {"Allow": ",".join([*methods, "OPTIONS"]), "Accept-Patch": ""})
                raise UserBindingError("Request method is not supported")
            except CommentReadError as error:
                raise UserRequestError(22, "视频不存在", str(error)) from None
            except PrivateCommentVideo as error:
                return _payload(None, 1, str(error))

        # Only the OAuth identity authorizes this route. Keep the bearer out of the request journal.
        metadata = replace(request, headers=tuple((name, value) for name, value in request.headers
                                                  if name.lower() != "authorization"))
        result = self.cycle.run(metadata, handle, client_id=oauth["clientId"])
        return replace(result, response=replace(result.response, body=b"")) if method == "HEAD" else result
