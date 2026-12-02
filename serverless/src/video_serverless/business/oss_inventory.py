"""Legacy OSS inventory manifest and CSV field mapping."""

from dataclasses import dataclass
from datetime import UTC, datetime

_FIELDS = {
    "Bucket": "bucketName", "Key": "objectName", "Size": "size",
    "StorageClass": "storageClass", "LastModifiedDate": "lastModifiedDate",
    "ETag": "eTag", "IsMultipartUploaded": "isMultipartUploaded", "EncryptionStatus": "encryptionStatus",
}


@dataclass(frozen=True)
class Shard:
    key: str
    size: int
    md5: str


@dataclass(frozen=True)
class Manifest:
    raw: dict
    schema: tuple[str, ...]
    shards: tuple[Shard, ...]

    @classmethod
    def parse(cls, raw: dict):
        if raw["fileFormat"].upper() != "CSV" or not isinstance(raw["files"], list):
            raise ValueError("invalid inventory format or file list")
        schema = tuple(field.strip() for field in raw["fileSchema"].split(","))
        if not {"Bucket", "Key"}.issubset(schema) or len(set(schema)) != len(schema) or "" in schema:
            raise ValueError("invalid inventory schema")
        shards = []
        for entry in raw["files"]:
            key, size, md5 = entry["key"], entry["size"], entry["MD5checksum"]
            if not isinstance(key, str) or not key or type(size) is not int or size < 0:
                raise ValueError("invalid inventory shard key or size")
            if not isinstance(md5, str) or (len(md5) != 32 or any(c not in "0123456789abcdefABCDEF" for c in md5)):
                raise ValueError("invalid inventory shard MD5")
            shards.append(Shard(key, size, md5.lower()))
        return cls(raw, schema, tuple(shards))

    def document(self, key, storage_bucket, batch_id, now, zone):
        generated = datetime.fromtimestamp(int(self.raw["creationTimestamp"]), UTC)
        day = generated.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        return dict(manifest=self.raw, manifestKey=key, snapshotSourceBucket=self.raw["sourceBucket"],
                    inventoryStorageBucket=storage_bucket, gzOssKeys=[part.key for part in self.shards],
                    ossGenerationTime=generated, inventoryGenerationDate=day, programBatchId=batch_id,
                    createTime=now, updateTime=now)


def items(rows, schema, decode_key, zone):
    for row in rows:
        if not row:
            continue
        if len(row) > len(schema):
            raise ValueError("inventory row exceeds schema")
        fields = dict(zip(schema, row))
        item = {target: fields.get(source) or None for source, target in _FIELDS.items()}
        if not item["bucketName"] or not item["objectName"]:
            raise ValueError("missing inventory object identity")
        item["objectName"] = decode_key(item["objectName"], errors="strict")
        if item["size"] is not None:
            size = int(item["size"])
            if not 0 <= size < 2**63:
                raise ValueError("invalid inventory object size")
            item["size"] = size
        if value := item["lastModifiedDate"]:
            # The Java pattern quotes 'Z' as a literal and parses in the service timezone.
            item["lastModifiedDate"] = datetime.strptime(value, "%Y-%m-%dT%H-%M-%SZ").replace(tzinfo=zone)
        for field in ("isMultipartUploaded", "encryptionStatus"):
            if item[field] is not None:
                item[field] = item[field].lower() == "true"
        yield item
