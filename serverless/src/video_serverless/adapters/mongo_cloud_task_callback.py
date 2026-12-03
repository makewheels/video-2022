"""Explicit replica-set transaction adapter for cloud callbacks."""

from datetime import UTC

from bson.codec_options import CodecOptions
from pymongo import WriteConcern

from video_serverless.adapters.mongo_local_covers import _id
from video_serverless.adapters.mongo_video_deletion import LIVE_VIDEO
from video_serverless.ports.video_readiness import LaneState


class MongoCompletionRecords:
    def __init__(self, database, session):
        self.db = database
        self.session = session

    def get(self, collection, ident):
        row = self.db[collection].find_one({"_id": _id(ident)}, session=self.session)
        if row is not None:
            row["_id"] = str(row["_id"])
        return row

    def patch(self, collection, ident, fields):
        result = self.db[collection].update_one({"_id": _id(ident)}, {"$set": fields}, session=self.session)
        if not result.matched_count:
            raise ValueError(f"missing {collection} record")

    def serialize_video(self, video_id):
        # Even two lanes which individually see PARTLY_COMPLETE must conflict and recompute.
        self.db.video.update_one({"_id": _id(video_id), **LIVE_VIDEO},
                                 {"$inc": {"cloudCompletionRevision": 1}}, session=self.session)

    def deleted_task(self, task_id):
        journals = self.db.videoDeletionJournal.find(
            {"snapshot.callbackTaskIds": task_id}, {"videoId": 1}, session=self.session)
        return any(self.db.video.find_one({"_id": _id(row["videoId"]), **LIVE_VIDEO},
                                          {"_id": 1}, session=self.session) is None for row in journals)

    def video(self, video_id):
        return self.get("video", video_id)

    def lanes(self, transcode_ids):
        rows = self.db.transcode.find({"_id": {"$in": [_id(i) for i in transcode_ids]}}, session=self.session)
        return tuple(LaneState(r.get("provider"), r.get("currentProvider"), r.get("status")) for r in rows)

    def update_status(self, video_id, status):
        self.patch("video", video_id, {"status": status})

    def file_by_key(self, key):
        return self.db.file.find_one({"key": key}, session=self.session)

    def save_file(self, document):
        self.db.file.insert_one(document, session=self.session)

    def segment(self, transcode_id, index):
        return self.db.tsFile.find_one({"transcodeId": str(transcode_id), "tsIndex": index}, session=self.session)

    def segments(self, transcode_id):
        return list(self.db.tsFile.find({"transcodeId": str(transcode_id)}, session=self.session))

    def insert_segments(self, documents):
        self.db.tsFile.insert_many(documents, session=self.session)

    def save_transcode(self, document):
        self.patch("transcode", document["_id"], {k: v for k, v in document.items() if k != "_id"})


class MongoCloudTaskCallbacks:
    def __init__(self, database):
        self.db = database.with_options(codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
                                        write_concern=WriteConcern(w="majority"))

    def atomic(self, operation):
        with self.db.client.start_session() as session:
            return session.with_transaction(lambda active: operation(MongoCompletionRecords(self.db, active)),
                                            write_concern=self.db.write_concern)

    def due(self, now, limit):
        query = {"deadline": {"$lte": now}, "$or": [
            {"readyPending": True},
            {"status": "PROCESSING", "operation": {"$in": ["COVER", "TRANSCODE"]}},
            {"status": {"$in": ["SUBMITTED", "FALLBACK_PENDING"]}, "operation": "TRANSCODE"},
        ]}
        return self.db.fcTask.find(query).sort([("deadline", 1), ("_id", 1)]).limit(limit)
