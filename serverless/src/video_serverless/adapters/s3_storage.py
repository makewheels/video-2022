"""S3-compatible object storage (AWS SigV4) over boto3, used instead of the OSS SDK.

Alibaba Cloud OSS exposes an S3-compatible endpoint (``s3.oss-<region>.aliyuncs.com``)
that only accepts virtual-hosted requests. This module keeps the small result surface
the backend adapters expect (read/metadata/list/ACL/presign) so adapters stay focused
on domain behaviour.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from types import SimpleNamespace

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

DEFAULT_REGION = "cn-beijing"
DEFAULT_S3_ENDPOINT = "https://s3.oss-cn-beijing.aliyuncs.com"


class OssError(Exception):
    def __init__(self, status=0, code="", message=""):
        super().__init__(message or code or "object storage error")
        self.status = status
        self.code = code


class NoSuchKey(OssError):
    pass


class ServerError(OssError):
    pass


def s3_endpoint(value):
    """Return the virtual-hosted S3 endpoint URL for an OSS endpoint value."""
    value = (value or "").strip().rstrip("/")
    if not value:
        return DEFAULT_S3_ENDPOINT
    if value.startswith(("http://", "https://")):
        return value
    if value.startswith("s3."):
        return "https://" + value
    if value.startswith("oss-") or value.startswith("oss."):
        return "https://s3." + value
    return "https://" + value


def _error_status(error):
    response = getattr(error, "response", {}) or {}
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode") or 0
    code = (response.get("Error") or {}).get("Code") or ""
    return int(status), str(code)


def _translate(error, *, head=False):
    status, code = _error_status(error)
    if status == 404 or code in ("NoSuchKey", "NotFound", "404"):
        if head:
            return ServerError(404, code or "NoSuchKey")
        return NoSuchKey(404, code or "NoSuchKey")
    if status >= 500:
        return ServerError(status, code)
    return OssError(status, code)


def _timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return int(value.astimezone(UTC).timestamp())
    if isinstance(value, (int, float)):
        return int(value)
    return None


class _Headers(Mapping):
    def __init__(self, values):
        self._values = {str(key).lower(): str(value) for key, value in values.items()}

    def __getitem__(self, key):
        return self._values[key.lower()]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)


class _GetResult:
    def __init__(self, body, response):
        self._body = body
        self._closed = False
        self.content_length = response.get("ContentLength")
        raw_etag = response.get("ETag")
        self.etag = raw_etag.strip('"') if isinstance(raw_etag, str) else raw_etag
        self.last_modified = _timestamp(response.get("LastModified"))
        self.headers = _Headers({
            "content-length": response.get("ContentLength", 0),
            "content-type": response.get("ContentType", "application/octet-stream"),
            "x-oss-storage-class": response.get("StorageClass", "Standard"),
            "etag": raw_etag or "",
        })
        # Adapters release the response through the historical ``resp.response`` handle.
        self.resp = SimpleNamespace(response=self)

    def read(self, size=-1):
        return self._body.read(size)

    def close(self):
        if not self._closed:
            self._closed = True
            self._body.close()


class _HeadResult:
    def __init__(self, response):
        self.content_length = response.get("ContentLength", 0)
        raw_etag = response.get("ETag")
        self.etag = raw_etag.strip('"') if isinstance(raw_etag, str) else raw_etag
        self.content_type = response.get("ContentType")
        self.last_modified = _timestamp(response.get("LastModified"))
        self.storage_class = response.get("StorageClass", "Standard")
        self.headers = _Headers({
            "content-length": self.content_length,
            "content-type": self.content_type or "",
            "x-oss-storage-class": self.storage_class,
        })


class _ListResult:
    def __init__(self, response):
        self.object_list = [
            SimpleNamespace(
                key=item.get("Key"),
                size=item.get("Size", 0),
                etag=(item.get("ETag") or "").strip('"'),
                storage_class=item.get("StorageClass", "Standard"),
                last_modified=_timestamp(item.get("LastModified")),
            )
            for item in response.get("Contents", []) or []
        ]
        self.is_truncated = bool(response.get("IsTruncated"))
        self.next_continuation_token = response.get("NextContinuationToken") or ""


class S3Bucket:
    """Minimal S3 bucket facade matching the adapter call sites."""

    def __init__(self, bucket, *, endpoint, access_key_id, secret_key, region=None,
                 session_token=None, client=None):
        self.bucket = bucket
        self.endpoint = s3_endpoint(endpoint)
        self.region = region or DEFAULT_REGION
        self._client = client
        self._access_key_id = access_key_id
        self._secret_key = secret_key
        self._session_token = session_token

    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3", endpoint_url=self.endpoint, region_name=self.region,
                aws_access_key_id=self._access_key_id, aws_secret_access_key=self._secret_key,
                aws_session_token=self._session_token,
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        return self._client

    def get_object(self, key, *, byte_range=None):
        params = {"Bucket": self.bucket, "Key": key}
        if byte_range:
            params["Range"] = byte_range
        try:
            response = self.client.get_object(**params)
        except ClientError as error:
            raise _translate(error) from None
        body = response["Body"]
        return _GetResult(body, {**response, "Body": body})

    def head_object(self, key):
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            raise _translate(error, head=True) from None
        return _HeadResult(response)

    def object_exists(self, key):
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            status, code = _error_status(error)
            if status == 404 or code in ("NoSuchKey", "NotFound", "404"):
                return False
            raise _translate(error, head=True) from None
        return True

    def delete_object(self, key):
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            raise _translate(error) from None

    def put_object_acl(self, key, acl):
        try:
            self.client.put_object_acl(Bucket=self.bucket, Key=key, ACL=acl)
        except ClientError as error:
            raise _translate(error) from None

    def list_objects_v2(self, *, prefix="", continuation_token="", max_keys=1000):
        params = {"Bucket": self.bucket, "Prefix": prefix, "MaxKeys": max_keys}
        if continuation_token:
            params["ContinuationToken"] = continuation_token
        try:
            response = self.client.list_objects_v2(**params)
        except ClientError as error:
            raise _translate(error) from None
        return _ListResult(response)

    def sign_url(self, method, key, validity_seconds, slash_safe=None):
        del slash_safe  # kept for callers from the OSS SDK era
        if str(method).upper() != "GET":
            raise ValueError("Only GET presigned URLs are supported")
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=int(validity_seconds))

    def put_object(self, key, body, *, content_type=None, acl=None):
        params = {"Bucket": self.bucket, "Key": key, "Body": body}
        if content_type:
            params["ContentType"] = content_type
        if acl:
            params["ACL"] = acl
        self.client.put_object(**params)


def bucket_from_config(config):
    return S3Bucket(
        config["OSS_BUCKET"], endpoint=config.get("S3_ENDPOINT") or config.get("OSS_ENDPOINT"),
        region=config.get("S3_REGION", DEFAULT_REGION),
        access_key_id=config["OSS_ACCESS_KEY_ID"], secret_key=config["OSS_ACCESS_KEY_SECRET"])


def now_utc():
    return datetime.now(UTC)


def epoch_seconds(moment=None):
    return int((moment or now_utc()).timestamp())


__all__ = [
    "DEFAULT_REGION", "DEFAULT_S3_ENDPOINT", "NoSuchKey", "OssError", "S3Bucket", "ServerError",
    "bucket_from_config", "s3_endpoint",
]
