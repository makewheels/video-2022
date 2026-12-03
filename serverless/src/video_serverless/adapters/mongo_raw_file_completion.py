"""Raw completion uses the existing mapped Video/File save behavior."""

from video_serverless.adapters.mongo_local_covers import MongoLocalCovers, _id
from video_serverless.adapters.mongo_video_deletion import LIVE_VIDEO


class MongoRawFileCompletion(MongoLocalCovers):
    def by_md5(self, digest):
        row = self._collection("file").find_one({"md5": digest, "deleted": False})
        if row is not None:
            return {"_id": str(row["_id"]), "videoId": str(row["videoId"]), "key": row["key"]}
        return None

    def lanes(self, ids):
        return self._collection("transcode").find(
            {"_id": {"$in": [_id(value) for value in ids]}}, {"status": 1, "m3u8Key": 1})

    def update_status(self, video_id, status):
        result = self._collection("video").update_one({"_id": _id(video_id), **LIVE_VIDEO},
                                                      {"$set": {"status": status}})
        return result.matched_count == 1

    def update_md5(self, file_id, digest):
        self._collection("file").update_one({"_id": _id(file_id)}, {"$set": {"md5": digest}})

    def save_file(self, document):
        return self._files.save(document, existing=True)

    def save_video(self, document):
        return super().save_video(document, existing=True)
