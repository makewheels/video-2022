"""Targeted Mongo writes for legacy and serverless video metadata."""

from dataclasses import replace

from video_serverless.adapters.mongo_video_status import _id
from video_serverless.ports.video_deletion import DeletionStep as Step
from video_serverless.ports.video_deletion import VideoDeletionSnapshot

_BY_VIDEO_ID = frozenset({
    Step.PLAY_ITEMS, Step.WATCH_LOGS, Step.HEARTBEATS, Step.PROGRESS, Step.LEGACY_TASKS,
    Step.CLOUD_TASKS, Step.COMMENTS, Step.VIDEO_LIKES, Step.SHARE_LINKS,
})


class MongoVideoDeletion:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def find_video(self, video_id):
        return self.database_provider().video.find_one(
            {"_id": _id(video_id)}, {"uploaderId": 1, "rawFileId": 1, "coverId": 1})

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
        task_keys = self._task_sidecars(db, match, shared_refs)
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
        )

    @staticmethod
    def _task_sidecars(db, match, shared_refs):
        for collection in (db.fcTask, db.cloudTaskInbox):
            with collection.find(match, {"refId": 1, "payloadSnapshot.outputDir": 1}) as tasks:
                for task in tasks:
                    directory = (task.get("payloadSnapshot") or {}).get("outputDir")
                    if directory and task.get("refId") not in shared_refs:
                        yield directory.rstrip("/") + "/result.json"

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
        video_id = snapshot.video_id
        if step in _BY_VIDEO_ID:
            db[step.value].delete_many({"videoId": video_id})
        elif step is Step.PLAYLIST_REFERENCES:
            db.playlist.update_many({"videoList.videoId": video_id}, {"$pull": {"videoList": {"videoId": video_id}}})
        elif step is Step.SEGMENTS:
            for ids in snapshot.segment_ids:
                if ids:
                    db.tsFile.delete_many({"_id": {"$in": list(map(_id, ids))}})
        elif step is Step.TRANSCODES:
            db.transcode.delete_many({"videoId": video_id, "_id": {"$in": list(map(_id, snapshot.transcode_ids))}})
        elif step is Step.COVER_FILE:
            if snapshot.cover_file_id is not None and snapshot.cover_file_id != snapshot.raw_file_id:
                db.file.delete_one({"_id": _id(snapshot.cover_file_id)})
        elif step is Step.COVER:
            if snapshot.cover_id is not None:
                db.cover.delete_one({"_id": _id(snapshot.cover_id)})
        elif step is Step.RAW_FILE:
            if snapshot.raw_file_id is not None and not snapshot.shared_raw_record:
                db.file.delete_one({"_id": _id(snapshot.raw_file_id)})
        elif step is Step.COMMENT_LIKES:
            for comment_id in snapshot.comment_ids:
                db.comment_like.delete_many({"commentId": comment_id})
        elif step is Step.VIDEO:
            key = _id(video_id)
            result = db.video.delete_one({"_id": key, "uploaderId": snapshot.uploader_id})
            if not result.deleted_count and db.video.find_one({"_id": key}, {"_id": 1}):
                raise RuntimeError("Video ownership changed during deletion")
        else:
            raise ValueError("Invalid deletion step")


def _playlist_sidecar(key):
    if key is None:
        return None
    separator = max(key.rfind("/"), key.rfind("\\"))
    return key[:separator + 1] + "result.json" if separator > 0 else None
