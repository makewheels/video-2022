"""Mongo persistence for raw command acceptance and lease recovery."""

from datetime import UTC

from bson.codec_options import CodecOptions
from pymongo import ReturnDocument, WriteConcern


class MongoTaskInbox:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    @property
    def collection(self):
        return self.database_provider().get_collection(
            "rawCompletionInbox", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
            write_concern=WriteConcern(w="majority"))

    def ensure_indexes(self):
        self.collection.create_index([("status", 1), ("deadline", 1)])

    def create(self, document):
        return self.collection.find_one_and_update(
            {"_id": document["_id"]}, {"$setOnInsert": document}, upsert=True,
            return_document=ReturnDocument.AFTER)

    def get(self, task_id):
        return self.collection.find_one({"_id": task_id})

    def change(self, observed, fields):
        match = {k: observed[k] for k in ("_id", "attemptId", "status", "deadline", "deliveryCount")}
        return self.collection.find_one_and_update(match, {"$set": fields}, return_document=ReturnDocument.AFTER)

    def due(self, now, limit):
        return self.collection.find({
            "status": {"$in": ["CREATED", "SUBMITTED", "PROCESSING"]}, "deadline": {"$lte": now}
        }).sort("deadline", 1).limit(limit)
