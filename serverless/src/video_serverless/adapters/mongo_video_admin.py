"""Patch only requested fields and return the same document version that was updated."""

from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ReturnDocument

from video_serverless.adapters.mongo_video_status import _id


def _portable(value):
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
    if isinstance(value, dict):
        return {key: _portable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_portable(item) for item in value]
    return value


class MongoVideoAdmin:
    def __init__(self, database_provider, clock):
        self.database_provider = database_provider
        self.clock = clock

    def _entity(self, document):
        if document is None:
            return None
        for key in ("createTime", "updateTime"):
            if key not in document:
                document[key] = self.clock()
        return _portable(document)

    def find(self, video_id):
        return self._entity(self.database_provider().video.find_one({"_id": _id(video_id)}))

    def transcodes(self, video_id):
        collection = self.database_provider().get_collection("transcode")
        with collection.find({"videoId": video_id}) as cursor:
            return tuple(_portable({"createTime": self.clock(), "status": "CREATED"} | doc) for doc in cursor)

    def update_owned(self, video_id, uploader_id, fields):
        collection = self.database_provider().video
        query = {"_id": _id(video_id), "uploaderId": uploader_id}
        if not fields:
            return self._entity(collection.find_one(query))
        return self._entity(collection.find_one_and_update(
            query, {"$set": fields}, return_document=ReturnDocument.AFTER))
