"""Stream from an explicitly supplied S3-compatible bucket."""

import hashlib


class OssRawObjects:
    def __init__(self, bucket):
        self.bucket = bucket

    def md5(self, key):
        digest = hashlib.md5(usedforsecurity=False)
        result = self.bucket.get_object(key)
        try:
            while chunk := result.read(1024 * 1024):
                digest.update(chunk)
        finally:
            result.close()
        return digest.hexdigest()

    def exists(self, key):
        return self.bucket.object_exists(key)

    def delete(self, key):
        self.bucket.delete_object(key)
