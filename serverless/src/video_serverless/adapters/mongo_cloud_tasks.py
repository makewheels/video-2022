"""Majority-durable cloud intent, replay-safe media projections and deadline scans."""

from dataclasses import replace
from datetime import UTC

from bson.codec_options import CodecOptions
from pymongo import ReturnDocument, WriteConcern

from video_serverless.adapters.mongo_cloud_task_callback import MongoCompletionRecords
from video_serverless.adapters.mongo_local_covers import _id
from video_serverless.adapters.mongo_task_inbox import MongoTaskInbox
from video_serverless.adapters.mongo_video_deletion import active_video, with_active_video
from video_serverless.business.cloud_transcode_output import persist_cloud_transcode
from video_serverless.business.local_output_registration import LocalOutputRegistration

SUCCESS = ("FINISHED", "TranscodeSuccess")
TERMINAL = (*SUCCESS, "FAILED")


class MongoCloudTaskInbox(MongoTaskInbox):
    @property
    def collection(self):
        return self.database_provider().get_collection(
            "cloudTaskInbox", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
            write_concern=WriteConcern(w="majority"))

    def create(self, document):
        db = self.database_provider()
        raw_id = document.get("youtubeRawFileId")

        def create(session, video):
            if raw_id is not None and (
                    video.get("videoType") != "YOUTUBE" or video.get("status") != "PREPARE_TRANSCODING"
                    or video.get("transcodeMode") == "LOCAL" or str(video.get("rawFileId")) != raw_id):
                return None
            row = self.collection.find_one_and_update(
                {"_id": document["_id"]}, {"$setOnInsert": document},
                upsert=True, return_document=ReturnDocument.AFTER, session=session)
            if raw_id is not None:
                # The status and durable probe become visible together, before any outbound request.
                db.video.update_one({"_id": video["_id"]}, {"$set": {"status": "TRANSCODING"}}, session=session)
            return row

        return with_active_video(db, document["videoId"], create)

    def change(self, observed, fields):
        match = {k: observed[k] for k in ("_id", "attemptId", "status", "deadline")}
        match["paidRevision"] = observed.get("paidRevision")

        def change(session, _video):
            return self.collection.find_one_and_update(
                match, {"$set": fields}, return_document=ReturnDocument.AFTER, session=session)

        return with_active_video(self.database_provider(), observed["videoId"], change)

    def due(self, now, limit):
        return self.collection.find({"deadline": {"$lte": now}, "$or": [
            {"status": {"$in": ["CREATED", "SUBMITTED", "PROCESSING", "RETRY_WAIT"]}},
            {"status": "DEAD", "failureRecorded": False}]}).sort("deadline", 1).limit(limit or 0)


class MongoCloudMedia:
    def __init__(self, database_provider, ids, clock, timezone, access_base_url, *,
                 registration: LocalOutputRegistration):
        self.database_provider = database_provider
        self.ids = ids
        self.clock = clock
        self.timezone = timezone
        self.access_base_url = access_base_url
        self.registration = registration

    def collection(self, name):
        return self.database_provider().get_collection(name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
                                                      write_concern=WriteConcern(w="majority"))

    def video(self, video_id):
        return self.collection("video").find_one(active_video(video_id))

    def active(self, video_id):
        return self.collection("video").find_one(active_video(video_id), {"_id": 1}) is not None

    def source(self, video_id):
        video = self.video(video_id)
        if video is None:
            return None
        source = self.collection("file").find_one({"_id": _id(video["rawFileId"])})
        if source is None and not self.active(video_id):
            return None
        month = video["createTime"].astimezone(self.timezone).strftime("%Y%m")
        return source["key"], f"videos/{video['uploaderId']}/{month}/{video_id}"

    def prepare_cover(self, video_id, prefix):
        return with_active_video(self.database_provider(), video_id,
                                 lambda session, video: self._prepare_cover(video_id, prefix, session, video))

    def _prepare_cover(self, video_id, prefix, session, video):
        # One durable allocation for retries, even before either legacy record exists.
        allocation = self.collection("cloudTaskInbox").find_one_and_update(
            {"_id": "cover-allocation-" + video_id}, {"$setOnInsert": {
                "fileId": self.ids.long_id("f_"), "coverId": self.ids.long_id("c_")},
                "$set": {"videoId": video_id}}, upsert=True, return_document=ReturnDocument.AFTER, session=session)
        ref, file_id = allocation["coverId"], allocation["fileId"]
        key = f"{prefix}/cover/{ref}/{file_id}.jpg"
        now = self.clock()
        self.collection("file").update_one({"_id": file_id}, {"$setOnInsert": dict(
            uploaderId=video["uploaderId"], videoId=video_id, fileType="COVER", videoType=video["videoType"],
            fileStatus="CREATED", provider="ALIYUN_OSS", key=key, deleted=False, hasLink=False,
            createTime=now, updateTime=now)}, upsert=True, session=session)
        self.collection("cover").update_one({"_id": ref}, {"$setOnInsert": dict(
            createTime=now, userId=video["uploaderId"], videoId=video_id, status="CREATED", fileId=file_id,
            key=key, accessUrl=self.access_base_url + key, extension="jpg", provider="ALIYUN_CLOUD_FUNCTION_COVER",
            jobId="fc-COVER-" + ref)}, upsert=True, session=session)
        self.collection("video").update_one({"_id": _id(video_id)}, {"$set": {"coverId": ref}}, session=session)
        return ref, key

    def prepare_lane(self, video_id, record):
        return with_active_video(self.database_provider(), video_id,
                                 lambda session, video: self._prepare_lane(video_id, record, session, video))

    def _prepare_lane(self, video_id, record, session, video):
        self.collection("transcode").update_one({"_id": record["_id"]}, {"$setOnInsert": dict(
            record, videoId=video_id, userId=video["uploaderId"], status="CREATED", createTime=self.clock())},
            upsert=True, session=session)
        self.collection("video").update_one({"_id": _id(video_id)}, {"$addToSet": {"transcodeIds": record["_id"]}},
                                            session=session)
        return True

    def playlist(self, ref_id, key):
        self.collection("transcode").update_one({"_id": ref_id, "status": {"$nin": TERMINAL}},
                                                {"$set": {"m3u8Key": key}})

    def probe(self, video_id, media):
        fields = {k: media[k] for k in ("width", "height", "displayWidth", "displayHeight", "videoCodec",
                  "audioCodec", "frameRate", "frameRateMode", "sar", "rotation", "pixFmt", "bitDepth",
                  "colorPrimaries", "colorTransfer", "colorSpace", "colorRange", "dynamicRange",
                  "audioTrackCount", "audioTracks") if k in media}
        fields.update(duration=media.get("durationMs"), bitrate=media.get("bitrateBps", 0), response={"probe": media})
        self.collection("video").update_one(active_video(video_id), {"$set": {"mediaInfo": fields}})

    def cover_records(self):
        database = self.database_provider().with_options(
            codec_options=CodecOptions(tz_aware=True, tzinfo=UTC), write_concern=WriteConcern(w="majority"))
        return MongoCompletionRecords(database, None)

    def finish(self, task, manifest):
        database = self.database_provider()
        with_active_video(database, task["videoId"], lambda session, video: self._finish(
            task=task, manifest=manifest, database=database, session=session, video=video))

    def _finish(self, task, manifest, database, session, video):
        ref = task["refId"]
        if task["operation"] == "COVER":
            cover = self.collection("cover").find_one({"_id": ref}, session=session)
            key = manifest["imageKey"]
            file = self.collection("file").update_one({"_id": cover["fileId"]},
                                                      {"$set": {"fileStatus": "READY", "key": key}}, session=session)
            if not file.matched_count:
                raise RuntimeError("Missing cover file")
            self.collection("cover").update_one({"_id": ref, "status": {"$ne": "READY"}}, {"$set": dict(
                status="READY", finishTime=self.clock(), key=key, accessUrl=self.access_base_url + key,
                result=manifest)}, session=session)
        else:
            records = MongoCompletionRecords(database=database, session=session)
            lane = records.get("transcode", ref)
            if lane is None or lane.get("videoId") != task["videoId"]:
                raise ValueError("missing transcode")
            if lane["status"] not in TERMINAL:
                if lane.get("m3u8Key") != manifest["playlistKey"]:
                    raise ValueError("playlist key changed before registration")
                registration = replace(self.registration, store=records)
                persist_cloud_transcode(registration=registration, lane=lane, manifest=manifest)
            self.aggregate(task["videoId"], session=session, video=video)

    def failed(self, task):
        with_active_video(self.database_provider(), task["videoId"],
                          lambda session, video: self._failed(task, session, video))

    def _failed(self, task, session, video):
        if task["operation"] == "PROBE":
            self.collection("video").update_one({"_id": _id(task["videoId"]), "status": {"$ne": "READY"}},
                                                {"$set": {"status": "TRANSCODE_FAILED"}}, session=session)
        if task["operation"] == "TRANSCODE":
            self.collection("transcode").update_one({"_id": task["refId"], "status": {"$nin": TERMINAL}},
                {"$set": {"status": "FAILED", "errorMessage": task["errorMessage"]}}, session=session)
            self.aggregate(task["videoId"], session=session, video=video)

    def aggregate(self, video_id, *, session=None, video=None):
        if video is None:
            video = self.video(video_id)
        if video is None:
            return
        ids = video["transcodeIds"]
        statuses = [r.get("status") for r in self.collection("transcode").find(
            {"_id": {"$in": [_id(ref) for ref in ids]}}, {"status": 1}, session=session)]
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
                                            {"$set": {"status": status}}, session=session)
