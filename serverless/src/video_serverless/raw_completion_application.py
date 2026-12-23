"""Protected HTTP acceptance of asynchronous raw-file processing."""

from dataclasses import dataclass

from video_serverless.business.file_uploads import UploadFileError
from video_serverless.business.raw_file_completion import RawCompletionRequests
from video_serverless.request_cycle import RequestCycle
from video_serverless.user_application import UserBindingError, UserRequestError, _parameter
from video_serverless.video_responses import video_result

RAW_COMPLETION_PATH = "/video/rawFileUploadFinish"
_ERRORS = {22: "视频不存在", 25: "视频已就绪", 31: "文件不存在", 32: "文件未就绪"}


@dataclass(frozen=True)
class RawCompletionApplication:
    requests: RawCompletionRequests
    cycle: RequestCycle

    def accept(self, video_id: str) -> None:
        try:
            self.requests.accept(video_id)
        except UploadFileError as error:
            raise UserRequestError(error.code, _ERRORS[error.code], error.detail) from None

    def dispatch(self, request, body=b""):
        def handle(metadata, identity):
            if metadata.method not in {"GET", "HEAD"}:
                raise UserBindingError("Request method is not supported")
            self.accept(_parameter(metadata, "videoId"))
            return video_result(None)

        return self.cycle.run(request, handle, protected=True)
