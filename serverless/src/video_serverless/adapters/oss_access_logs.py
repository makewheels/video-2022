"""Explicitly scoped access to the supplied OSS log data bucket."""

import hashlib
from contextlib import contextmanager

from video_serverless.business.oss_access_logs import records
from video_serverless.ports.oss_access_batches import LogPage


def _md5(raw: bytes) -> str:
    return hashlib.md5(raw, usedforsecurity=False).hexdigest()


class OssAccessLogs:
    def __init__(self, bucket):
        self.bucket = bucket

    def list_page(self, *, prefix: str, token: str | None, page_size: int) -> LogPage:
        result = self.bucket.list_objects_v2(prefix=prefix, continuation_token=token or "", max_keys=page_size)
        next_token = None
        if result.is_truncated:
            next_token = result.next_continuation_token
            if not next_token:
                raise ValueError("Truncated OSS response is missing its continuation token")
        return LogPage(tuple(item.key for item in result.object_list), next_token)

    @contextmanager
    def open(self, key: str, batch_id: str, file_id: str, *,
             chunk_size: int = 65536, max_line_bytes: int = 1024 * 1024):
        result = self.bucket.get_object(key)
        try:
            yield records(result, _md5, batch_id, file_id, chunk_size=chunk_size, max_line_bytes=max_line_bytes)
        finally:
            result.resp.response.close()
