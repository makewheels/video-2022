"""Majority-durable MongoDB writes for signed access accounting."""

from datetime import UTC

_FILE_FIELDS = ("filename", "key", "size", "etag", "fileType", "provider", "videoType", "storageClass")


class MongoAccessFeeOutbox:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def _collection(self, name):
        from bson.codec_options import CodecOptions
        from pymongo import WriteConcern
        from pymongo.read_concern import ReadConcern

        return self.database_provider().get_collection(
            name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
            read_concern=ReadConcern("majority"), write_concern=WriteConcern(w="majority"),
        )

    def snapshot(self, claim, key):
        from video_serverless.adapters.mongo_hls import _key
        from video_serverless.adapters.mongo_users import _text

        database = self.database_provider()
        segment = database.get_collection("tsFile").find_one(
            {"_id": _key(claim.file_id), "key": key}, dict.fromkeys((*_FILE_FIELDS, "transcodeId"), 1),
        )
        if segment is None or not segment.get("transcodeId") or not claim.video_id:
            raise ValueError("File access metadata is incomplete")
        lane = database.get_collection("transcode").find_one(
            {"_id": _key(segment["transcodeId"])}, {"resolution": 1},
        )
        video = database.get_collection("video").find_one({"_id": _key(claim.video_id)}, {"ownerId": 1})
        if lane is None or video is None or not (owner := _text(video.get("ownerId"))):
            raise ValueError("File access attribution is incomplete")
        return {field: segment.get(field) for field in _FILE_FIELDS} | {
            "fileId": str(segment["_id"]), "userId": owner, "transcodeId": str(lane["_id"]),
            "resolution": _text(lane.get("resolution")),
        }

    @staticmethod
    def _insert_once(collection, row):
        from pymongo.errors import DuplicateKeyError

        key = {"_id": row["_id"]}
        if collection.find_one(key, {"_id": 1}) is not None:
            return
        try:
            collection.insert_one(row)
        except DuplicateKeyError:
            # A competing insert may be visible to the unique index before majority commit.
            if collection.find_one(key, {"_id": 1}) is None:
                raise

    def get(self, access_id):
        return self._collection("accessFeeOutbox").find_one({"_id": access_id})

    def enqueue(self, row):
        self._insert_once(self._collection("accessFeeOutbox"), row)

    def pending(self, limit):
        return self._collection("accessFeeOutbox").find({"status": "pending"}).sort(
            [("updatedAt", 1), ("_id", 1)],
        ).limit(limit)

    def change(self, observed, fields):
        match = {field: observed[field] for field in ("_id", "status", "attempts")}
        return self._collection("accessFeeOutbox").update_one(match, {"$set": fields}).matched_count == 1

    def save_log(self, row):
        document = {field: value for field, value in row.items() if field != "id"}
        self._insert_once(self._collection("fileAccessLog"), document | {"_id": row["accessId"]})

    def save_fee(self, row):
        from bson.decimal128 import Decimal128

        document = row | {field: Decimal128(row[field]) for field in ("amount", "unitPrice", "feePrice")}
        self._insert_once(self._collection("ossAccessFee"), document | {"_id": row["accessId"]})

    def delivered(self, *, access_id):
        key = {"_id": access_id}
        return all(
            self._collection(name).find_one(key, {"_id": 1}) is not None
            for name in ("fileAccessLog", "ossAccessFee")
        )
