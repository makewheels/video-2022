"""Legacy watchLog insert and Int64 video count increment, sharing the lazy provider."""

import hashlib
import json
from decimal import Decimal

from bson import ObjectId
from bson.decimal128 import Decimal128
from bson.int64 import Int64
from pymongo import ReadPreference, ReturnDocument, WriteConcern
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern

from video_serverless.adapters.mongo_users import _text
from video_serverless.ports.watch_log import WatchVideo


def _id(value):
    return ObjectId(value) if ObjectId.is_valid(value) else value


def _ip_document(value):
    if isinstance(value, dict):
        if any(not isinstance(key, str) or "." in key for key in value):
            raise ValueError("Legacy IP map key cannot be stored")
        return {key: _ip_document(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_ip_document(item) for item in value]
    if isinstance(value, Decimal):
        return Decimal128(value)
    return value


class _ClaimConflict(Exception):
    pass


class MongoWatchLogStore:
    def __init__(self, database_provider):
        self._database_provider = database_provider

    def video_exists(self, video_id):
        return self._database_provider().get_collection("video").find_one(
            {"_id": _id(video_id)}, {"_id": 1}, max_time_ms=1_000
        ) is not None

    def duplicate(self, video_id, session_id, requested_status):
        return self._database_provider().get_collection("watchLog").find_one(
            {"videoId": video_id, "sessionId": session_id, "videoStatus": requested_status},
            {"_id": 1}, max_time_ms=1_000
        ) is not None

    def video(self, video_id):
        record = self._database_provider().get_collection("video").find_one(
            {"_id": _id(video_id)}, {"title": 1, "status": 1}, max_time_ms=1_000
        )
        return None if record is None else WatchVideo(
            _text(record["_id"]), _text(record.get("title")), _text(record.get("status", "CREATED")))

    def increment(self, video_id, **options):
        row = self._database_provider().get_collection("video").find_one_and_update(
            {"_id": _id(video_id)}, {"$inc": {"watch.watchCount": Int64(1)}},
            projection={"watch.watchCount": 1}, return_document=ReturnDocument.AFTER, upsert=False, **options
        )
        return None if row is None else row["watch"]["watchCount"]

    @staticmethod
    def _identity(event):
        visit = event.visit
        key = json.dumps([visit.video_id, visit.session_id, event.video_status]).encode()
        # Reuse Mongo's existing unique _id index without changing shared indexes.
        return ObjectId(hashlib.sha256(key).digest()[:12])

    def count_once(self, event):
        db = self._database_provider()
        store = MongoWatchLogStore(lambda: db)
        identity = self._identity(event)
        visit = event.visit

        def write(active):
            try:
                store.save(event, identity, session=active)
            except DuplicateKeyError as error:
                raise _ClaimConflict from error
            count = store.increment(visit.video_id, session=active)
            if count is None:
                raise ValueError("Watch increment did not return a count")
            return count

        # Unsupported deployments must fail the transactional write without fallback.
        try:
            with db.client.start_session() as session:
                return session.with_transaction(
                    write, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern(w="majority"),
                    read_preference=ReadPreference.PRIMARY,
                )
        except _ClaimConflict:
            query = {"_id": identity, "videoId": visit.video_id, "sessionId": visit.session_id,
                     "videoStatus": event.video_status}
            if db.get_collection("watchLog").find_one(query, {"_id": 1}, max_time_ms=1000) is None:
                raise
            return None

    def save_once(self, event):
        visit = event.visit
        identity = self._identity(event)
        try:
            self.save(event, identity)
        except DuplicateKeyError:
            if self.duplicate(visit.video_id, visit.session_id, event.video_status):
                return False
            raise
        return True

    def save(self, event, identity=None, **options):
        visit = event.visit
        fields = {"videoId": visit.video_id, "clientId": visit.client_id, "sessionId": visit.session_id,
                  "viewerId": visit.viewer_id, "ip": visit.ip, "userAgent": visit.user_agent,
                  "videoStatus": event.video_status, "createTime": event.created_at}
        document = {key: value for key, value in fields.items() if value is not None}
        if identity is not None:
            document["_id"] = identity
        if event.ip_info is not None:
            document["ipInfo"] = _ip_document(event.ip_info)
        self._database_provider().get_collection("watchLog").insert_one(document, **options)
