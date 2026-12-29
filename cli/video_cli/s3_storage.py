"""S3-compatible (AWS SigV4) upload helpers for the CLI."""

import os

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

DEFAULT_REGION = "cn-beijing"


def s3_endpoint(value):
    value = (value or "").strip().rstrip("/")
    if not value:
        raise RuntimeError("OSS endpoint is empty")
    if value.startswith(("http://", "https://")):
        return value.replace("://oss-", "://s3.oss-")
    if value.startswith("s3."):
        return "https://" + value
    if value.startswith("oss-"):
        return "https://s3." + value
    return "https://" + value


def client_for(credentials):
    return boto3.client(
        "s3", endpoint_url=s3_endpoint(credentials["endpoint"]),
        region_name=credentials.get("region", DEFAULT_REGION),
        aws_access_key_id=credentials["accessKeyId"], aws_secret_access_key=credentials["secretKey"],
        aws_session_token=credentials["sessionToken"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))


def upload_file(credentials, filepath, key, progress_callback=None):
    client = client_for(credentials)
    config = TransferConfig(multipart_threshold=5 * 1024 * 1024, multipart_chunksize=1024 * 1024,
                            max_concurrency=3)
    callback = None
    if progress_callback is not None:
        total = os.path.getsize(filepath)
        state = {"seen": 0}

        class _Progress:
            def __call__(self, bytes_amount):
                state["seen"] += bytes_amount
                progress_callback(state["seen"], total)

        callback = _Progress()
    client.upload_file(filepath, credentials["bucket"], key, Config=config, Callback=callback)


def upload_paths(credentials, mapping):
    """Upload an iterable of (local_path, key) pairs with a single client."""
    client = client_for(credentials)
    config = TransferConfig(multipart_threshold=5 * 1024 * 1024, multipart_chunksize=1024 * 1024,
                            max_concurrency=3)
    for local_path, key in mapping:
        client.upload_file(local_path, credentials["bucket"], key, Config=config)
