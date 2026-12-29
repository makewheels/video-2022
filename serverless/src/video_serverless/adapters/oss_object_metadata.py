"""Read metadata from an explicitly supplied S3-compatible bucket."""

from video_serverless.ports.object_metadata import ObjectMetadata


class OssObjectMetadata:
    def __init__(self, bucket):
        self.bucket = bucket

    def head(self, key):
        from video_serverless.adapters.s3_storage import ServerError

        try:
            result = self.bucket.head_object(key)
        except ServerError as error:
            # HEAD failures can omit the XML error body.
            if error.status == 404 and error.code in ("", "NoSuchKey"):
                return None
            raise
        return ObjectMetadata(result.content_length, result.etag, result.content_type,
                              result.last_modified * 1000)
