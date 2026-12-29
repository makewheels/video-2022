"""Explicit object bucket adapter: text for manifests/playlists, headers only for media objects."""

from datetime import UTC, datetime

from video_serverless.ports.local_output_registration import StoredOutput


class OssOutputObjects:
    def __init__(self, bucket):
        self._bucket = bucket

    def read_text(self, key):
        result = self._bucket.get_object(key)
        if result is None:
            return None
        try:
            # Java new String(bytes, UTF_8) replaces invalid byte sequences.
            return result.read().decode("utf-8", errors="replace")
        finally:
            result.close()

    def size(self, key):
        result = self._bucket.get_object(key)
        if result is None:
            return None
        try:
            return result.content_length or 0
        finally:
            # Never buffer a video segment just to verify its declared object size.
            result.close()

    def metadata(self, key):
        result = self._bucket.get_object(key)
        if result is None:
            return None
        try:
            modified = result.last_modified
            return StoredOutput(key, result.content_length, result.etag,
                                result.headers.get("x-oss-storage-class", "Standard"),
                                None if modified is None else datetime.fromtimestamp(modified, UTC))
        finally:
            result.close()

    def cover_metadata(self, key):
        from video_serverless.adapters.s3_storage import NoSuchKey, OssError

        try:
            return self.metadata(key)
        except NoSuchKey:
            return None
        except OssError:
            raise OSError("Could not read cover metadata") from None

    def publish_cover(self, key):
        from video_serverless.adapters.s3_storage import OssError

        try:
            self._bucket.put_object_acl(key, "public-read")
        except OssError:
            raise OSError("Could not update cover ACL") from None
