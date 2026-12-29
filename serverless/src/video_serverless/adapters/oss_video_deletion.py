"""Delete objects through the bucket already supplied by backend assembly."""


class OssVideoDeletion:
    def __init__(self, bucket):
        self.bucket = bucket

    def exists(self, key):
        return self.bucket.object_exists(key)

    def delete(self, key):
        from video_serverless.adapters.s3_storage import NoSuchKey

        try:
            self.bucket.delete_object(key)
        except NoSuchKey:
            # The object can disappear between the existence check and deletion.
            pass
