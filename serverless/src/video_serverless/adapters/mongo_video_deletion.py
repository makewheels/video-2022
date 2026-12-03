"""Targeted Mongo writes for legacy and serverless video metadata."""

from dataclasses import replace

from pymongo.write_concern import WriteConcern

from video_serverless.adapters.mongo_video_status import _id
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.ports.video_deletion import VideoDeletionSnapshot

LIVE_VIDEO = {"cascadeDeleting": {"$ne": True}}


def write_for_live_video(db, video_id, write):
    """Serialize related inserts with the cascade's snapshot fence."""
    def run(session):
        result = db.video.update_one({"_id": _id(video_id), **LIVE_VIDEO},
                                     {"$inc": {"cloudCompletionRevision": 1}}, session=session)
        if result.matched_count:
            return write(session)
        return None

    with db.client.start_session() as session:
        return session.with_transaction(run, write_concern=WriteConcern(w="majority"))


_BY_VIDEO_ID = frozenset({
    Step.PLAY_ITEMS, Step.WATCH_LOGS, Step.HEARTBEATS, Step.PROGRESS, Step.LEGACY_TASKS,
    Step.CLOUD_TASKS, Step.COMMENTS, Step.VIDEO_LIKES, Step.SHARE_LINKS,
})
_DELETE_ONE = frozenset({Step.COVER_FILE, Step.COVER, Step.RAW_FILE, Step.VIDEO})


def _document_targets(step, snapshot):
    video_id = snapshot.video_id
    if step in _BY_VIDEO_ID:
        return step.value, [{"videoId": video_id}]
    if step is Step.PLAYLIST_REFERENCES:
        return "playlist", [{"videoList.videoId": video_id}]
    if step is Step.SEGMENTS:
        return "tsFile", [{"_id": {"$in": list(map(_id, ids))}} for ids in snapshot.segment_ids if ids]
    if step is Step.TRANSCODES:
        return "transcode", [{"videoId": video_id, "_id": {"$in": list(map(_id, snapshot.transcode_ids))}}]
    if step is Step.COVER_FILE:
        ident = snapshot.cover_file_id
        return "file", [{"_id": _id(ident)}] if ident is not None and ident != snapshot.raw_file_id else []
    if step is Step.COVER:
        return "cover", [{"_id": _id(snapshot.cover_id)}] if snapshot.cover_id is not None else []
    if step is Step.RAW_FILE:
        ident = snapshot.raw_file_id
        return "file", [{"_id": _id(ident)}] if ident is not None and not snapshot.shared_raw_record else []
    if step is Step.COMMENT_LIKES:
        return "comment_like", [{"commentId": ident} for ident in snapshot.comment_ids]
    if step is Step.VIDEO:
        return "video", [{"_id": _id(video_id), "uploaderId": snapshot.uploader_id}]
    raise ValueError("Invalid deletion step")


class MongoVideoDeletionJournal:
    def __init__(self, database_provider, clock, new_attempt_id):
        self.database_provider = database_provider
        self.clock = clock
        self.new_attempt_id = new_attempt_id

    def _collection(self):
        return self.database_provider().videoDeletionJournal.with_options(write_concern=WriteConcern(w="majority"))

    def start(self, snapshot, steps):
        plan = []
        for step in steps:
            keys = snapshot.object_keys(step)
            if keys is None:
                collection, queries = _document_targets(step, snapshot)
                plan.append({"step": step.value, "collection": collection, "queries": queries})
            else:
                plan.append({"step": step.value, "keys": list(dict.fromkeys(keys))})
        ident = self.new_attempt_id()
        self._collection().insert_one({
            "_id": ident, "videoId": snapshot.video_id, "status": "RUNNING", "createTime": self.clock(),
            "snapshot": {
                "steps": plan,
                "callbackTaskIds": list(snapshot.callback_task_ids),
                "sharedRawRecord": snapshot.shared_raw_record,
                "sharedRawObject": snapshot.shared_raw_object,
            },
            "events": [],
        })
        return ident

    def record(self, attempt_id, event, *, status=None):
        now = self.clock()
        update = {"$push": {"events": {"time": now, **event}}}
        if status is not None:
            update["$set"] = {"status": status, "finishTime": now}
        result = self._collection().update_one({"_id": attempt_id, "status": "RUNNING"}, update)
        if result.matched_count != 1:
            raise RuntimeError("Missing or finished video deletion journal")


class MongoVideoDeletion:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def find_video(self, video_id):
        return self.database_provider().video.find_one(
            {"_id": _id(video_id)}, {"uploaderId": 1, "rawFileId": 1, "coverId": 1, "cloudCompletionRevision": 1})

    def fence_callbacks(self, snapshot):
        db = self.database_provider()
        match = {"_id": _id(snapshot.video_id), "uploaderId": snapshot.uploader_id,
                 "cloudCompletionRevision": snapshot.callback_revision}
        result = db.video.with_options(write_concern=WriteConcern(w="majority")).update_one(
            match, {"$set": {"cascadeDeleting": True}})
        if not result.matched_count:
            raise RuntimeError("Video changed while preparing deletion")

    def snapshot(self, video_id, video):
        db = self.database_provider()
        match = {"videoId": video_id}
        other_video = {"_id": {"$ne": video["_id"]}}
        transcode_ids = []
        segment_ids = []
        transcode_keys = []
        shared_keys = set()
        shared_lanes = set()
        with db.transcode.find(match, {"tsFileIds": 1, "m3u8Key": 1}) as transcodes:
            for transcode in transcodes:
                lane = str(transcode["_id"])
                key = transcode.get("m3u8Key")
                sidecar = _playlist_sidecar(key)
                if db.video.find_one(other_video | {"transcodeIds": lane}, {"_id": 1}):
                    shared_lanes.add(lane)
                    shared_keys.update((key, sidecar))
                    continue
                transcode_ids.append(lane)
                transcode_keys.extend(key for key in (key, sidecar) if key is not None)
                ids = tuple(transcode.get("tsFileIds") or ())
                if ids:
                    segment_ids.append(ids)

        # A segment row can also be referenced by more than one lane.
        all_segments = list(dict.fromkeys(ident for ids in segment_ids for ident in ids))
        shared_segments = set()
        if all_segments:
            query = {"_id": {"$nin": list(map(_id, transcode_ids))}, "tsFileIds": {"$in": all_segments}}
            with db.transcode.find(query, {"tsFileIds": 1}) as other_lanes:
                shared_segments.update(ident for lane in other_lanes for ident in lane["tsFileIds"])
        segment_ids = tuple(tuple(ident for ident in ids if ident not in shared_segments) for ids in segment_ids)
        for ids in segment_ids:
            if ids:
                with db.tsFile.find({"_id": {"$in": list(map(_id, ids))}}, {"key": 1}) as segments:
                    transcode_keys.extend(row["key"] for row in segments if row.get("key") is not None)

        cover_id = video.get("coverId")
        shared_cover = cover_id is not None and db.video.find_one(other_video | {"coverId": cover_id}, {"_id": 1})
        cover = {} if shared_cover else self._find_reference(db.cover, cover_id, {"fileId": 1, "key": 1})
        shared_refs = shared_lanes | ({cover_id} if shared_cover else set())
        task_ids, task_keys = self._task_outputs(db, match, shared_refs)
        raw_id = video.get("rawFileId")
        raw = self._find_reference(db.file, raw_id, {"md5": 1, "key": 1})
        shared_record, shared_object = self._raw_references(db, video, raw_id, raw)
        with db.comment.find(match, {"_id": 1}) as comments:
            comment_ids = tuple(str(row["_id"]) for row in comments)
        return VideoDeletionSnapshot(
            video_id=video_id,
            uploader_id=video["uploaderId"],
            comment_ids=comment_ids,
            segment_ids=segment_ids,
            transcode_ids=tuple(transcode_ids),
            transcode_keys=tuple(key for key in transcode_keys if key not in shared_keys),
            task_keys=tuple(key for key in task_keys if key not in shared_keys),
            cover_id=None if shared_cover else cover_id,
            cover_file_id=cover.get("fileId"),
            cover_key=cover.get("key"),
            raw_file_id=raw_id,
            raw_key=raw.get("key"),
            raw_md5=raw.get("md5"),
            shared_raw_record=shared_record,
            shared_raw_object=shared_object,
            callback_task_ids=task_ids,
            callback_revision=video.get("cloudCompletionRevision"),
        )

    @staticmethod
    def _task_outputs(db, match, shared_refs):
        ids, keys = [], []
        for collection in (db.fcTask, db.cloudTaskInbox):
            with collection.find(match, {"refId": 1, "payloadSnapshot.outputDir": 1}) as tasks:
                for task in tasks:
                    ids.append(str(task["_id"]))
                    directory = (task.get("payloadSnapshot") or {}).get("outputDir")
                    if directory and task.get("refId") not in shared_refs:
                        keys.append(directory.rstrip("/") + "/result.json")
        return tuple(ids), tuple(keys)

    @staticmethod
    def _find_reference(collection, reference, projection):
        return {} if reference is None else collection.find_one({"_id": _id(reference)}, projection) or {}

    @staticmethod
    def _raw_references(db, video, raw_id, raw):
        if raw_id is None:
            return False, False
        other_video = {"_id": {"$ne": video["_id"]}}
        shared_record = db.video.find_one(other_video | {"rawFileId": raw_id}, {"_id": 1}) is not None
        if shared_record:
            return True, True
        other_file = {"_id": {"$ne": _id(raw_id)}}
        object_matches = [{field: raw[field]} for field in ("md5", "key") if raw.get(field) is not None]
        if object_matches and db.file.find_one(
            other_file | {"$or": object_matches, "deleted": {"$ne": True}}, {"_id": 1}
        ):
            return False, True
        # A deduplicated upload can mark its own object deleted while still linking to the live original.
        key = raw.get("key")
        if key is not None:
            with db.file.find(other_file | {"linkFileKey": key, "hasLink": True}, {"_id": 1}) as links:
                for link in links:
                    if db.video.find_one(other_video | {"rawFileId": str(link["_id"])}, {"_id": 1}):
                        return False, True
        return False, False

    def refresh_raw_references(self, snapshot):
        shared_record, shared_object = self._raw_references(
            self.database_provider(), {"_id": _id(snapshot.video_id)}, snapshot.raw_file_id,
            {"key": snapshot.raw_key, "md5": snapshot.raw_md5},
        )
        return replace(snapshot, shared_raw_record=snapshot.shared_raw_record or shared_record,
                       shared_raw_object=snapshot.shared_raw_object or shared_object)

    def apply(self, step, snapshot):
        db = self.database_provider()
        name, queries = _document_targets(step, snapshot)
        collection = db[name]
        for query in queries:
            if step is Step.PLAYLIST_REFERENCES:
                collection.update_many(query, {"$pull": {"videoList": {"videoId": snapshot.video_id}}})
            elif step in _DELETE_ONE:
                result = collection.delete_one(query)
                if step is Step.VIDEO and not result.deleted_count and collection.find_one(
                    {"_id": query["_id"]}, {"_id": 1}
                ):
                    raise RuntimeError("Video ownership changed during deletion")
            else:
                collection.delete_many(query)


def _playlist_sidecar(key):
    if key is None:
        return None
    separator = max(key.rfind("/"), key.rfind("\\"))
    return key[:separator + 1] + "result.json" if separator > 0 else None
