import gzip
import hashlib
import io
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from bson import BSON, Int64

from video_serverless.adapters.oss_inventory import OssInventoryReader

NOW = datetime(2026, 12, 1, tzinfo=UTC)
SCHEMA = "Key, Bucket, Size, StorageClass, LastModifiedDate, ETag, IsMultipartUploaded, EncryptionStatus"
ROW = b'"a%2Fb+c,d",bucket,7,Standard,2026-12-01T08-00-00Z,tag,TRUE,false\r\n'


class ShardStream(io.BytesIO):
    def read(self, size=-1):
        assert 0 < size <= 65536
        return super().read(size)


class Bucket:
    bucket_name = "data"

    def __init__(self, parts):
        self.parts = dict(parts)
        self.manifest = dict(fileFormat="CSV", fileSchema=SCHEMA, sourceBucket="bucket", creationTimestamp="0",
                             files=[dict(key=k, size=len(v), MD5checksum=hashlib.md5(v).hexdigest().upper())
                                    for k, v in parts])
        self.opened = []

    def get_object(self, key):
        data = json.dumps(self.manifest).encode() if key == "manifest.json" else self.parts[key]
        stream = io.BytesIO(data) if key == "manifest.json" else ShardStream(data)
        stream.resp = SimpleNamespace(response=stream)
        self.opened.append((key, stream))
        return stream

    def read(self):
        return OssInventoryReader(self, lambda: NOW).open("manifest.json", "inventory", "batch")


def test_single_csv_bson_and_parent():
    bucket = Bucket([("one.csv", ROW)])
    with bucket.read() as (parent, rows):
        assert parent["manifest"] == bucket.manifest
        assert parent["gzOssKeys"] == ["one.csv"]
        assert parent["inventoryStorageBucket"] == "data"
        [item] = rows
        assert item["inventoryId"] == parent["_id"] == "inventory"
        assert item["programBatchId"] == "batch"
        decoded = BSON.encode(item).decode()
        assert type(decoded["size"]) is Int64 and decoded["size"] == 7
        assert decoded["lastModifiedDate"] == NOW.replace(tzinfo=None)
        assert decoded["inventoryGenerationDate"] == datetime(1969, 12, 31, 16)
        assert decoded["objectName"] == "a/b+c,d"
        assert decoded["eTag"] == "tag"
        assert decoded["isMultipartUploaded"] is True and decoded["encryptionStatus"] is False
    assert all(stream.closed for _, stream in bucket.opened)


def test_multiple_shards_in_order_with_empty_and_missing_columns():
    bucket = Bucket([("z.csv", ROW), ("a.csv", b"second,bucket,,Archive\n")])
    with bucket.read() as (_, rows):
        assert next(rows)["size"] == 7
        assert [key for key, _ in bucket.opened] == ["manifest.json", "z.csv"]
        [second] = rows
        assert second["objectName"] == "second" and second["storageClass"] == "Archive"
        assert second["size"] is second["isMultipartUploaded"] is second["lastModifiedDate"] is None


def test_gzip_early_exit_closes_spool(monkeypatch):
    spool = io.BytesIO()
    monkeypatch.setattr("video_serverless.adapters.oss_inventory.TemporaryFile", lambda: spool)
    bucket = Bucket([("one.csv.gz", gzip.compress(ROW * 5000))])
    with bucket.read() as (_, rows):
        assert next(rows)["size"] == 7
    assert spool.closed


@pytest.mark.parametrize("damage", ["md5", "size", "gzip"])
def test_corrupt_shard_closes_files_and_stops(monkeypatch, damage):
    spool = io.BytesIO()
    monkeypatch.setattr("video_serverless.adapters.oss_inventory.TemporaryFile", lambda: spool)
    bucket = Bucket([("bad.gz", b"broken"), ("later.csv", ROW)])
    if damage == "md5":
        bucket.manifest["files"][0]["MD5checksum"] = "0" * 32
    if damage == "size":
        bucket.manifest["files"][0]["size"] += 1
    with bucket.read() as (_, rows), pytest.raises(gzip.BadGzipFile if damage == "gzip" else ValueError):
        list(rows)
    assert spool.closed
    assert [key for key, _ in bucket.opened] == ["manifest.json", "bad.gz"]
    assert all(stream.closed for _, stream in bucket.opened)
