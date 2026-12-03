"""Persist raw completion only against existing video and file records."""

from video_serverless.adapters.mongo_local_covers import MongoLocalCovers, _id
from video_serverless.adapters.mongo_video_deletion import active_video


class MongoRawFileCompletion(MongoLocalCovers):
    def save_file(self, document):
        return self._files.save(document)

    def by_md5(self, digest):
        row = self._collection("file").find_one({"md5": digest, "deleted": False})
        if row is not None:
            return {"_id": str(row["_id"]), "videoId": str(row["videoId"]), "key": row["key"]}
        return None

    def lanes(self, ids):
        return self._collection("transcode").find(
            {"_id": {"$in": [_id(value) for value in ids]}}, {"status": 1, "m3u8Key": 1})

    def update_status(self, video_id, status):
        result = self._collection("video").update_one(active_video(video_id), {"$set": {"status": status}})
        return result.matched_count == 1

    def update_md5(self, file_id, digest):
        self._collection("file").update_one({"_id": _id(file_id)}, {"$set": {"md5": digest}})
