"""Mongo checkpoints for one OSS bucket and source prefix."""

from datetime import UTC
from functools import cached_property

from video_serverless.ports.oss_access_batches import BatchProgress, BatchStatus

_FIELDS = {
    "date": "date",
    "batch_id": "batchId",
    "batch_number": "batchNumber",
    "input_token": "inputToken",
    "next_token": "nextToken",
    "status": "status",
    "attempts": "attempts",
    "objects_seen": "objectsSeen",
    "objects_parsed": "objectsParsed",
    "last_error": "lastError",
    "update_time": "updateTime",
    "keys": "keys",
    "revision": "revision",
}


class MongoOssAccessBatches:
    def __init__(self, database_provider, *, bucket_name: str, log_prefix: str, collection_name="ossAccessLogBatch"):
        self._database_provider = database_provider
        self._source = {"bucket": bucket_name, "prefix": log_prefix.rstrip("/")}
        self._collection_name = collection_name

    @cached_property
    def _collection(self):
        from bson.codec_options import CodecOptions

        collection = self._database_provider().get_collection(
            self._collection_name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
        )
        collection.create_index([("source", 1), ("date", 1), ("batchNumber", -1)], unique=True)
        return collection

    def latest(self, date: str) -> BatchProgress | None:
        document = self._collection.find_one({"source": self._source, "date": date}, sort=[("batchNumber", -1)])
        if document is None:
            return None
        fields = {name: document[field] for name, field in _FIELDS.items()}
        fields["force_reason"] = document.get("forceReason")
        fields["status"] = BatchStatus(fields["status"])
        if fields["keys"] is not None:
            fields["keys"] = tuple(fields["keys"])
        return BatchProgress(**fields)

    def save(self, batch: BatchProgress) -> bool:
        key = {"source": self._source, "date": batch.date, "batchId": batch.batch_id}
        document = {"_id": key, "source": self._source,
                    **{field: getattr(batch, name) for name, field in _FIELDS.items()}}
        document["status"] = batch.status.value
        if batch.force_reason is not None:
            document["forceReason"] = batch.force_reason
        if batch.revision:
            result = self._collection.replace_one({"_id": key, "revision": batch.revision - 1}, document)
            return result.matched_count == 1

        from pymongo.errors import DuplicateKeyError

        try:
            self._collection.insert_one(document)
        except DuplicateKeyError:
            return False
        return True
