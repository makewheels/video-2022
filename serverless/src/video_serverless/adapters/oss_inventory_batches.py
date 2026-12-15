"""Adapt a daily inventory manifest to the existing OSS batch checkpoint protocol."""

from contextlib import contextmanager
from datetime import UTC, datetime, time

from video_serverless.ports.oss_access_batches import LogPage


class OssInventoryBatches:
    def __init__(self, *, objects, reader, database_provider, prefix, zone):
        self.objects = objects
        self.reader = reader
        self.database_provider = database_provider
        self.prefix = prefix.rstrip("/")
        self.zone = zone

    def day_prefix(self, day):
        utc_day = datetime.combine(day, time.min, tzinfo=self.zone).astimezone(UTC).date()
        return f"{self.prefix}/{utc_day.isoformat()}"

    def list_page(self, *, prefix, token, page_size):
        # Keep discovery in one checkpoint. A missing manifest may appear on an earlier page before retry.
        while True:
            page = self.objects.list_page(prefix=prefix, token=token, page_size=page_size)
            for key in page.keys:
                if key.rsplit("/", 1)[-1] == "manifest.json":
                    return LogPage(keys=(key,), next_token=None)
            if page.next_token is None:
                raise ValueError("OSS inventory manifest was not found")
            if page.next_token == token:
                raise ValueError("OSS inventory continuation token did not advance")
            token = page.next_token

    @contextmanager
    def open(self, key, batch_id, file_id):
        parents = self.database_provider().get_collection("ossInventory")
        stored_parent = parents.find_one({"_id": batch_id})
        if stored_parent is not None and stored_parent["manifestKey"] != key:
            raise ValueError("Stored inventory manifest key does not match the batch checkpoint")
        # The parent pins the manifest. Only the batch checkpoint indicates that all rows were written.
        with self.reader.open(
            manifest_key=key, inventory_id=batch_id, batch_id=batch_id, stored_parent=stored_parent,
        ) as (parent, rows):
            if stored_parent is None:
                parents.update_one(
                    {"_id": batch_id, "manifestKey": key, "manifest": parent["manifest"]},
                    {"$setOnInsert": parent}, upsert=True,
                )
            yield rows

    def consume(self, batch_id, key, ordinal, row):
        # The page has one manifest, so its row ordinals are unique for the batch ID.
        self.database_provider().get_collection("ossInventoryItem").update_one(
            {"_id": f"{batch_id}:{ordinal}"}, {"$setOnInsert": row}, upsert=True,
        )
