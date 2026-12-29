"""S3-compatible object storage access: download raw input, upload outputs."""
import os

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

DEFAULT_REGION = "cn-beijing"


def s3_endpoint(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value:
        raise RuntimeError("OSS endpoint is empty")
    if value.startswith(("http://", "https://")):
        return value.replace("://oss-", "://s3.oss-")
    if value.startswith("s3."):
        return "https://" + value
    if value.startswith("oss-"):
        return "https://s3." + value
    return "https://" + value


class OssClient:
    def __init__(self, bucket_name: str, endpoint: str):
        access_key_id = os.environ.get("OSS_ACCESS_KEY_ID", "")
        access_key_secret = os.environ.get("OSS_SECRET_KEY", "")
        if not access_key_id or not access_key_secret:
            raise RuntimeError("OSS 凭证未配置（OSS_ACCESS_KEY_ID / OSS_SECRET_KEY）")
        self.bucket_name = bucket_name
        self.client = boto3.client(
            "s3", endpoint_url=s3_endpoint(endpoint), region_name=os.environ.get("S3_REGION", DEFAULT_REGION),
            aws_access_key_id=access_key_id, aws_secret_access_key=access_key_secret,
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))

    def download(self, key: str, local_path: str):
        self.client.download_file(self.bucket_name, key, local_path)

    def upload_file(self, local_path: str, key: str):
        self.client.upload_file(local_path, self.bucket_name, key)

    def upload_text(self, text: str, key: str):
        self.client.put_object(Bucket=self.bucket_name, Key=key, Body=text.encode("utf-8"))

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket_name, Key=key)
        except ClientError as error:
            status = (error.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if status == 404:
                return False
            raise
        return True

    def head(self, key: str):
        return self.client.head_object(Bucket=self.bucket_name, Key=key)
