"""Explicitly scoped access to a log object in the supplied OSS data bucket."""

import hashlib
from contextlib import contextmanager

from video_serverless.business.oss_access_logs import records


def _md5(raw: bytes) -> str:
    return hashlib.md5(raw, usedforsecurity=False).hexdigest()


class OssAccessLogs:
    def __init__(self, bucket):
        self.bucket = bucket

    @contextmanager
    def open(self, key: str, batch_id: str, file_id: str, *,
             chunk_size: int = 65536, max_line_bytes: int = 1024 * 1024):
        result = self.bucket.get_object(key)
        try:
            yield records(result, _md5, batch_id, file_id, chunk_size=chunk_size, max_line_bytes=max_line_bytes)
        finally:
            result.resp.response.close()
