"""Optional HTTP client for the existing Hong Kong function."""

import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from video_serverless.ports.youtube import FileTransfer, VideoTransfer, YoutubeResponse


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class YoutubeHttpClient:
    def __init__(self, base_url: str, *, timeout: float = 30):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect)

    def _send(self, path: str, body: VideoTransfer | FileTransfer | None = None) -> YoutubeResponse:
        request = Request(self._base_url + path)
        if body is not None:
            request.data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request.add_header("Content-Type", "application/json")
            request.add_header("X-Fc-Invocation-Type", "Async")
        try:
            response = self._opener.open(request, timeout=self._timeout)
        except HTTPError as error:
            response = error
        with response:
            return YoutubeResponse(response.status, response.read())

    def get_file_extension(self, youtube_video_id: str) -> YoutubeResponse:
        return self._send("/youtube/getFileExtension?" + urlencode({"youtubeVideoId": youtube_video_id}))

    def get_video_info(self, youtube_video_id: str) -> YoutubeResponse:
        return self._send("/youtube/getVideoInfo?" + urlencode({"youtubeVideoId": youtube_video_id}))

    def transfer_video(self, body: VideoTransfer) -> YoutubeResponse:
        return self._send("/youtube/transferVideo", body)

    def transfer_file(self, body: FileTransfer) -> YoutubeResponse:
        return self._send("/youtube/transferFile", body)

    def health_check(self) -> YoutubeResponse:
        return self._send("/healthCheck")

    def proxy_health_check(self) -> YoutubeResponse:
        return self._send("/2016-08-15/proxy/video-2022-hongkong.LATEST/video-2022-youtube/healthCheck")
