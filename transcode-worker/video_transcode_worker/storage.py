"""S3-compatible storage adapter for the GPU transcode worker (AWS SigV4 via boto3)."""

from datetime import UTC, datetime

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

DEFAULT_REGION = "cn-beijing"


def s3_endpoint(value):
    value = (value or "").strip().rstrip("/")
    if not value:
        raise ValueError("OSS_ENDPOINT is empty")
    if value.startswith(("http://", "https://")):
        return value.replace("://oss-", "://s3.oss-")
    if value.startswith("s3."):
        return "https://" + value
    if value.startswith("oss-"):
        return "https://s3." + value
    return "https://" + value


class _Body:
    def __init__(self, body):
        self._body = body

    def read(self, size=-1):
        return self._body.read(size)

    def close(self):
        self._body.close()


class _Head:
    def __init__(self, response):
        self.content_length = response.get("ContentLength", 0)
        modified = response.get("LastModified")
        self.last_modified = int(modified.astimezone(UTC).timestamp()) if isinstance(modified, datetime) else modified


class S3Store:
    def __init__(self, bucket, *, endpoint, region=None, access_key_id, secret_key, session_token=None, client=None):
        self.bucket = bucket
        self.endpoint = s3_endpoint(endpoint)
        self._client = client
        self._access_key_id = access_key_id
        self._secret_key = secret_key
        self._session_token = session_token
        self._region = region or DEFAULT_REGION

    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3", endpoint_url=self.endpoint, region_name=self._region,
                aws_access_key_id=self._access_key_id, aws_secret_access_key=self._secret_key,
                aws_session_token=self._session_token,
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        return self._client

    def object_exists(self, key):
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            status = (error.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if status == 404:
                return False
            raise
        return True

    def get_object(self, key):
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        return _Body(response["Body"])

    def head_object(self, key):
        return _Head(self.client.head_object(Bucket=self.bucket, Key=key))

    def get_object_to_file(self, key, local_path):
        self.client.download_file(self.bucket, key, local_path)

    def put_object_from_file(self, key, local_path):
        self.client.upload_file(local_path, self.bucket, key)
