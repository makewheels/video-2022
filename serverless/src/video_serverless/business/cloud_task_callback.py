"""Complete the current paid attempt using persisted identity and validated objects."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.business.local_output_registration import LocalOutputRegistration
from video_serverless.business.output_validation import OutputValidation
from video_serverless.business.video_readiness import VideoReadiness
from video_serverless.ports.cloud_task_callback import CallbackStore, MpsJobs
from video_serverless.ports.local_covers import CoverIds
from video_serverless.ports.local_output_registration import RegistrationObjects
from video_serverless.ports.output_validation import OutputManifest, OutputObject


def _version_one(value):
    # Fastjson Number.intValue narrows numeric JSON values to a signed Java int.
    if isinstance(value, (int, float)):
        return int(value) % (2**32) == 1
    if isinstance(value, str) and value.removeprefix("+").isascii() and value.removeprefix("+").isdigit():
        return value.removeprefix("+").lstrip("0") == "1"
    return False


@dataclass(frozen=True)
class CloudTaskCallback:
    store: CallbackStore
    objects: RegistrationObjects
    manifest: Callable[[str], dict]
    ids: CoverIds
    clock: Callable[[], datetime]
    audit: Callable[[str], None]
    on_ready: Callable[[str], None]
    jobs: MpsJobs

    def handle(self, body):
        if not isinstance(body, dict) or any(not isinstance(body.get(k), str)
                                             for k in ("taskId", "attemptId", "status")):
            return 400
        code, claimed = self.store.atomic(lambda records: self._claim(records, body))
        if claimed:
            self._complete(body["taskId"], body["attemptId"])
        return code

    def _claim(self, records, body):
        task = records.get("fcTask", body["taskId"])
        if task is None:
            return (200 if records.deleted_task(body["taskId"]) else 404), False
        if task["attemptId"] != body["attemptId"]:
            self.audit(f"ignored stale attempt task={task['_id']} attempt={body['attemptId']}")
            return 200, False
        if task["status"] in ("SUCCEEDED", "FAILED", "DEAD", "FALLBACK_PENDING"):
            return 200, False
        if self._discard_deleted(records, task):
            return 200, False
        if body["status"] not in ("SUCCEEDED", "FAILED"):
            return 400, False
        if body["status"] == "SUCCEEDED":
            folder = task.get("payloadSnapshot", {}).get("outputDir")
            if not folder or body.get("outputManifestKey") != folder + "/result.json":
                return 400, False
        if task["status"] != "SUBMITTED":
            return 200, False
        if task["operation"] not in ("TRANSCODE", "COVER"):
            return 400, False
        fields = {}
        if isinstance(body.get("requestId"), str):
            fields["fcRequestId"] = body["requestId"]
        if body["status"] == "FAILED":
            self._fail(records, task, body.get("errorMessage") or "cloud task failed", "FAILED", fields)
            return 200, False
        records.patch("fcTask", task["_id"], fields | {"status": "PROCESSING",
                      "resultManifestKey": body["outputManifestKey"], "deadline": self.clock() + timedelta(minutes=5)})
        return 200, True

    def _discard_deleted(self, records, task):
        video = records.video(task["videoId"])
        if video is not None and video.get("cascadeDeleting") is not True:
            return False
        fields = {"readyPending": False}
        if task["status"] in ("SUBMITTED", "PROCESSING", "FALLBACK_PENDING"):
            fields.update(status="DEAD", finishTime=self.clock(), errorMessage="Video deleted")
        records.patch("fcTask", task["_id"], fields)
        return True

    def _fail(self, records, task, reason, status, fields):
        records.patch("fcTask", task["_id"], fields | {"status": status, "errorMessage": str(reason)[:500],
                                                      "finishTime": self.clock()})
        if task["operation"] == "TRANSCODE":
            lane = records.get("transcode", task["refId"])
            if lane and lane["status"] not in ("FINISHED", "TranscodeSuccess", "READY"):
                records.patch("transcode", task["refId"], {"status": "FAILED", "errorMessage": str(reason)[:500]})
                self._advance(records, task)

    def _advance(self, records, task):
        video_id = task["videoId"]
        records.serialize_video(video_id)
        video = records.video(video_id)
        ids = tuple(video["transcodeIds"])
        if len(records.lanes(ids)) != len(set(ids)):
            raise ValueError("missing referenced transcode")
        status = VideoReadiness(records).advance(video_id, ids, video.get("status"))
        if status == "READY" and video.get("status") != status:
            records.patch("fcTask", task["_id"], {"readyPending": True, "deadline": self.clock()})

    def _complete(self, task_id, attempt):
        def register(records):
            task = records.get("fcTask", task_id)
            if not task or task["attemptId"] != attempt or task["status"] != "PROCESSING":
                return
            if self._discard_deleted(records, task):
                return
            records.serialize_video(task["videoId"])
            if task.get("completionJobId"):
                lane = records.get("transcode", task["refId"])
                if not lane or lane.get("jobId") != task["completionJobId"]:
                    raise ValueError("MPS job identity changed")
                result = {"playlistKey": lane["m3u8Key"]}
            else:
                result = self.manifest(task["resultManifestKey"])
                if (not result or not _version_one(result.get("schemaVersion")) or result.get("taskId") != task_id
                        or result.get("attemptId") != attempt or result.get("operation") != task["operation"]):
                    raise ValueError("manifest identity mismatch")
            if task["operation"] == "TRANSCODE":
                self._transcode(records, task, result)
                self._advance(records, task)
            elif task["operation"] == "COVER":
                self._cover(records, task, result)
            else:
                raise ValueError("unsupported operation")
            records.patch("fcTask", task_id, {"status": "SUCCEEDED", "finishTime": self.clock()})

        self.store.atomic(register)
        self._notify(task_id)

    def _notify(self, task_id):
        def claim(records):
            task = records.get("fcTask", task_id)
            now = self.clock()
            if task and task.get("readyPending") and task["deadline"] <= now:
                if self._discard_deleted(records, task):
                    return None
                records.patch("fcTask", task_id, {"deadline": now + timedelta(minutes=5)})
                return task["videoId"]
            return None

        video_id = self.store.atomic(claim)
        if video_id is not None:
            self.on_ready(video_id)
            def clear(records):
                if records.get("fcTask", task_id) is not None:
                    records.patch("fcTask", task_id, {"readyPending": False})

            self.store.atomic(clear)

    def _transcode(self, records, task, result):
        lane = records.get("transcode", task["refId"])
        if lane is None or lane["videoId"] != task["videoId"]:
            raise ValueError("missing transcode")
        if lane["status"] in ("FINISHED", "TranscodeSuccess"):
            return
        objects = result.get("objects")
        declared = None if objects is None else tuple(OutputObject(o["key"], o["size"]) for o in objects)
        error = OutputValidation(self.objects).validate(lane["m3u8Key"], OutputManifest(result.get("playlistKey"),
                                                                                        declared))
        if error:
            raise ValueError(error)
        codecs = result.get("hlsCodecs")
        if codecs is not None and (not codecs or any(c not in
                "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.," for c in codecs)):
            raise ValueError("invalid playback codecs")
        if task.get("completionJobId"):
            lane.update(currentProvider="ALIYUN_MPS_TRANSCODE", status="TranscodeSuccess")
        else:
            lane.update(status="FINISHED")
            for src, dst in (("width", "actualWidth"), ("height", "actualHeight"), ("frameRate", "actualFrameRate"),
                             ("dynamicRange", "actualDynamicRange"), ("hlsCodecs", "actualCodecs")):
                if src in result:
                    lane[dst] = result[src]
        lane["finishTime"] = self.clock()
        LocalOutputRegistration(records, self.objects, self.ids, self.clock, self.audit).persist(lane)

    def _cover(self, records, task, result):
        cover = records.get("cover", task["refId"])
        if not cover or cover["videoId"] != task["videoId"]:
            raise ValueError("missing cover")
        if cover.get("status") == "READY":
            return
        key = result.get("imageKey")
        if not key or key != task["payloadSnapshot"].get("imageKey"):
            raise ValueError("cover key mismatch")
        obj = self.objects.metadata(key)
        if not obj or obj.size <= 0:
            raise ValueError("empty cover")
        records.patch("file", cover["fileId"], {"key": key, "fileStatus": "READY", "size": obj.size,
                      "etag": obj.etag, "storageClass": obj.storage_class, "uploadTime": obj.upload_time})
        fields = {"status": "READY", "key": key, "finishTime": self.clock(), "result": result}
        if cover.get("accessUrl") and cover.get("key"):
            fields["accessUrl"] = cover["accessUrl"].replace(cover["key"], key)
        records.patch("cover", task["refId"], fields)

    def recover(self, limit=100):
        if limit <= 0:
            return 0
        count = 0
        errors = []
        for task in self.store.due(self.clock(), limit):
            try:
                self._recover_task(task)
            except Exception as error:
                # A bad manifest or unavailable provider must not starve other due work.
                self.store.atomic(lambda records: self._defer(records, task))
                errors.append(error)
            count += 1
        if errors:
            raise ExceptionGroup("cloud task recovery failed", errors)
        return count

    def _defer(self, records, observed):
        current = records.get("fcTask", observed["_id"])
        if current and all(current.get(k) == observed.get(k) for k in ("attemptId", "status", "deadline")):
            records.patch("fcTask", observed["_id"], {"deadline": self.clock() + timedelta(minutes=5)})

    def _recover_task(self, task):
        if task.get("readyPending"):
            self._notify(task["_id"])
        elif task["status"] == "PROCESSING":
            self._complete(task["_id"], task["attemptId"])
        elif task["operation"] == "TRANSCODE":
            self._poll(task)

    def _poll(self, observed):
        def lookup(records):
            task = records.get("fcTask", observed["_id"])
            if not task or self._discard_deleted(records, task):
                return False, None
            return True, records.get("transcode", observed["refId"])

        active, lane = self.store.atomic(lookup)
        if not active:
            return
        job = (lane or {}).get("jobId")
        result = self.jobs.query(job) if job else {"status": "FAILED", "errorMessage": "deadline expired without jobId"}

        def accept(records):
            task = records.get("fcTask", observed["_id"])
            if (not task or any(task.get(k) != observed.get(k) for k in ("attemptId", "status", "deadline"))
                    or (records.get("transcode", task["refId"]) or {}).get("jobId") != job):
                return False
            if self._discard_deleted(records, task):
                return False
            if result["status"] == "FAILED":
                self._fail(records, task, result.get("errorMessage") or "MPS job failed", "DEAD", {})
            elif result["status"] == "RUNNING":
                self._fail(records, task, "MPS job still running at deadline", "DEAD", {})
            elif result["status"] == "SUCCEEDED":
                records.patch("fcTask", task["_id"], {"status": "PROCESSING", "completionJobId": job,
                                                      "deadline": self.clock() + timedelta(minutes=5)})
                return True
            return False

        if self.store.atomic(accept):
            self._complete(observed["_id"], observed["attemptId"])
