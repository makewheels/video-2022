"""Opt-in inventory reader for an explicitly supplied OSS data bucket."""

import csv
import gzip
import hashlib
import io
import json
from contextlib import closing, contextmanager
from tempfile import TemporaryFile
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from bson import Int64

from video_serverless.business.oss_inventory import Manifest, items

_BEIJING = ZoneInfo("Asia/Shanghai")


class OssInventoryReader:
    def __init__(self, bucket, clock, *, zone=_BEIJING):
        self.bucket = bucket
        self.clock = clock
        self.zone = zone

    @contextmanager
    def _object(self, key):
        result = self.bucket.get_object(key)
        try:
            yield result
        finally:
            result.resp.response.close()

    def load_manifest(self, key):
        with self._object(key) as stream:
            return Manifest.parse(json.load(stream))

    @contextmanager
    def open(self, manifest_key, inventory_id, batch_id, *, stored_parent=None):
        """Yield the parent document and a scoped, single-pass iterator of item documents."""
        if stored_parent is None:
            manifest = self.load_manifest(manifest_key)
            parent = manifest.document(manifest_key, self.bucket.bucket_name, batch_id, self.clock(), self.zone)
            parent["_id"] = inventory_id
        else:
            parent = stored_parent
            manifest = Manifest.parse(parent["manifest"])
        with closing(self._items(manifest, parent, inventory_id)) as rows:
            yield parent, rows

    def _items(self, manifest, parent, inventory_id):
        inherited = {key: parent[key] for key in ("programBatchId", "ossGenerationTime", "inventoryGenerationDate")}
        for shard in manifest.shards:
            with TemporaryFile() as spool:
                digest = hashlib.md5(usedforsecurity=False)
                with self._object(shard.key) as stream:
                    while block := stream.read(65536):
                        if spool.tell() + len(block) > shard.size:
                            raise ValueError("inventory shard size mismatch")
                        digest.update(block)
                        spool.write(block)
                if spool.tell() != shard.size or digest.hexdigest() != shard.md5:
                    raise ValueError("inventory shard size or MD5 mismatch")
                spool.seek(0)
                data = gzip.GzipFile(fileobj=spool) if shard.key.endswith(".gz") else spool
                with io.TextIOWrapper(data, encoding="utf-8-sig", newline="") as lines:
                    for item in items(csv.reader(lines, strict=True), manifest.schema, unquote, self.zone):
                        if item["size"] is not None:
                            item["size"] = Int64(item["size"])
                        now = self.clock()
                        yield dict(item, **inherited, inventoryId=inventory_id, createTime=now, updateTime=now)
