"""Majority-durable cloud intent, replay-safe media projections and deadline scans."""

from datetime import UTC

from bson.codec_options import CodecOptions
from pymongo import ReturnDocument, WriteConcern

from video_serverless.adapters.mongo_local_covers import _id
from video_serverless.adapters.mongo_task_inbox import MongoTaskInbox

SUCCESS = ("FINISHED", "TranscodeSuccess")
TERMINAL = (*SUCCESS, "FAILED")


class MongoCloudTaskInbox(MongoTaskInbox):
    @property
    def collection(self):
        return self.database_provider().get_collection(
            "cloudTaskInbox", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
            write_concern=WriteConcern(w="majority"))

    def change(self, observed, fields):
        match = {k: observed[k] for k in ("_id", "attemptId", "status", "deadline")}
        return self.collection.find_one_and_update(match, {"$set": fields}, return_document=ReturnDocument.AFTER)

    def due(self, now, limit):
        return self.collection.find({"deadline": {"$lte": now}, "$or": [
            {"status": {"$in": ["CREATED", "SUBMITTED", "PROCESSING", "RETRY_WAIT"]}},
            {"status": "DEAD", "failureRecorded": False}]}).sort("deadline", 1).limit(limit)


class MongoCloudMedia:
    def __init__(self, database_provider, ids, clock, timezone, access_base_url):
        self.database_provider = database_provider
        self.ids = ids
        self.clock = clock
        self.timezone = timezone
        self.access_base_url = access_base_url

    def collection(self, name):
        return self.database_provider().get_collection(name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
                                                      write_concern=WriteConcern(w="majority"))

    def video(self, video_id):
        return self.collection("video").find_one({"_id": _id(video_id)})

    def source(self, video_id):
        video = self.video(video_id)
        source = self.collection("file").find_one({"_id": _id(video["rawFileId"])})
        month = video["createTime"].astimezone(self.timezone).strftime("%Y%m")
        return source["key"], f"videos/{video['uploaderId']}/{month}/{video_id}"

    def prepare_cover(self, video_id, prefix):
        video = self.video(video_id)
        # One durable allocation for retries, even before either legacy record exists.
        allocation = self.collection("cloudTaskInbox").find_one_and_update(
            {"_id": "cover-allocation-" + video_id}, {"$setOnInsert": {
                "fileId": self.ids.long_id("f_"), "coverId": self.ids.long_id("c_")}},
            upsert=True, return_document=ReturnDocument.AFTER)
        ref, file_id = allocation["coverId"], allocation["fileId"]
        key = f"{prefix}/cover/{ref}/{file_id}.jpg"
        now = self.clock()
        self.collection("file").update_one({"_id": file_id}, {"$setOnInsert": dict(
            uploaderId=video["uploaderId"], videoId=video_id, fileType="COVER", videoType=video["videoType"],
            fileStatus="CREATED", provider="ALIYUN_OSS", key=key, deleted=False, hasLink=False,
            createTime=now, updateTime=now)}, upsert=True)
        self.collection("cover").update_one({"_id": ref}, {"$setOnInsert": dict(
            createTime=now, userId=video["uploaderId"], videoId=video_id, status="CREATED", fileId=file_id,
            key=key, accessUrl=self.access_base_url + key, extension="jpg", provider="ALIYUN_CLOUD_FUNCTION_COVER",
            jobId="fc-COVER-" + ref)}, upsert=True)
        self.collection("video").update_one({"_id": _id(video_id)}, {"$set": {"coverId": ref}})
        return ref, key

    def prepare_lane(self, video_id, record):
        video = self.video(video_id)
        self.collection("transcode").update_one({"_id": record["_id"]}, {"$setOnInsert": dict(
            record, videoId=video_id, userId=video["uploaderId"], status="CREATED", createTime=self.clock())},
            upsert=True)
        self.collection("video").update_one({"_id": _id(video_id)}, {"$addToSet": {"transcodeIds": record["_id"]}})

    def playlist(self, ref_id, key):
        self.collection("transcode").update_one({"_id": ref_id, "status": {"$nin": TERMINAL}},
                                                {"$set": {"m3u8Key": key}})

    def probe(self, video_id, media):
        fields = {k: media[k] for k in ("width", "height", "displayWidth", "displayHeight", "videoCodec",
                  "audioCodec", "frameRate", "frameRateMode", "sar", "rotation", "pixFmt", "bitDepth",
                  "colorPrimaries", "colorTransfer", "colorSpace", "colorRange", "dynamicRange",
                  "audioTrackCount", "audioTracks") if k in media}
        fields.update(duration=media.get("durationMs"), bitrate=media.get("bitrateBps", 0), response={"probe": media})
        self.collection("video").update_one({"_id": _id(video_id)}, {"$set": {"mediaInfo": fields}})

    def finish(self, task, manifest):
        ref = task["refId"]
        if task["operation"] == "COVER":
            cover = self.collection("cover").find_one({"_id": ref})
            key = manifest["imageKey"]
            file = self.collection("file").update_one({"_id": cover["fileId"]},
                                                      {"$set": {"fileStatus": "READY", "key": key}})
            if not file.matched_count:
                raise RuntimeError("Missing cover file")
            self.collection("cover").update_one({"_id": ref, "status": {"$ne": "READY"}}, {"$set": dict(
                status="READY", finishTime=self.clock(), key=key, accessUrl=self.access_base_url + key,
                result=manifest)})
        else:
            fields = {name: manifest[key] for name, key in (
                ("actualWidth", "width"), ("actualHeight", "height"), ("actualCodecs", "hlsCodecs"),
                ("actualDynamicRange", "dynamicRange"), ("actualFrameRate", "frameRate")) if key in manifest}
            self.collection("transcode").update_one({"_id": ref, "status": {"$nin": TERMINAL}},
                {"$set": dict(fields, status="FINISHED", finishTime=self.clock())})
            self.aggregate(task["videoId"])

    def failed(self, task):
        if task["operation"] == "PROBE":
            self.collection("video").update_one({"_id": _id(task["videoId"]), "status": {"$ne": "READY"}},
                                                {"$set": {"status": "TRANSCODE_FAILED"}})
        if task["operation"] == "TRANSCODE":
            self.collection("transcode").update_one({"_id": task["refId"], "status": {"$nin": TERMINAL}},
                {"$set": {"status": "FAILED", "errorMessage": task["errorMessage"]}})
            self.aggregate(task["videoId"])

    def aggregate(self, video_id):
        video = self.video(video_id)
        ids = video["transcodeIds"]
        statuses = [r.get("status") for r in self.collection("transcode").find(
            {"_id": {"$in": [_id(ref) for ref in ids]}}, {"status": 1})]
        if not statuses:
            return
        successes = sum(status in SUCCESS for status in statuses)
        if successes == len(ids):
            status = "READY"
        elif statuses.count("FAILED") == len(ids):
            status = "TRANSCODE_FAILED"
        elif successes:
            status = "TRANSCODING_PARTLY_COMPLETE"
        else:
            status = "TRANSCODING"
        protected = ["READY"]
        if status == "TRANSCODING":
            protected.extend(["TRANSCODING_PARTLY_COMPLETE", "TRANSCODE_FAILED"])
        self.collection("video").update_one({"_id": _id(video_id), "status": {"$nin": protected}},
                                            {"$set": {"status": status}})
