"""Spring-compatible IDs and atomic uniqueness for concurrent share creation."""

from datetime import UTC
from threading import Lock

from bson import Int64
from bson.codec_options import CodecOptions
from pymongo.errors import DuplicateKeyError

from video_serverless.adapters.mongo_video_status import _id
from video_serverless.ports.share_links import ShareConflict


class MongoShareLinks:
    def __init__(self, database_provider):
        self._database_provider = database_provider
        self._indexes_ready = False
        self._lock = Lock()

    def _collection(self):
        return self._database_provider().get_collection(
            "shareLink", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))

    def video_exists(self, video_id):
        return self._database_provider().video.find_one({"_id": _id(video_id)}, {"_id": 1}) is not None

    def by_code(self, code):
        return self._collection().find_one({"shortCode": code})

    def record_click(self, code, referrer):
        self._collection().update_one(
            {"shortCode": code}, {"$inc": {"clickCount": 1}, "$set": {"lastReferrer": referrer}})

    def for_creator(self, video_id, user_id):
        return self._collection().find_one({"videoId": video_id, "createdBy": user_id})

    def _ensure_indexes(self, collection):
        with self._lock:
            if self._indexes_ready:
                return
            # Spring can create the same unique key under a different index name.
            if not any(list(index["key"].items()) == [("shortCode", 1)] and index.get("unique")
                       and not index.get("partialFilterExpression") for index in collection.list_indexes()):
                collection.create_index("shortCode", unique=True)
            collection.create_index([("videoId", 1), ("createdBy", 1)], unique=True,
                                    partialFilterExpression={"videoId": {"$type": "string"}})
            self._indexes_ready = True

    def insert(self, document):
        collection = self._collection()
        self._ensure_indexes(collection)
        row = {**document, "clickCount": Int64(0)}
        try:
            collection.insert_one(row)
        except DuplicateKeyError as error:
            raise ShareConflict from error
        return row
