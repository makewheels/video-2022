"""Recoverable self-hosted AUTO jobs. Only the CREATED CAS winner may send."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.ports.cloud_tasks import CloudMedia, CloudObjects, CloudSubmitClient
from video_serverless.ports.task_inbox import TaskInbox

CPU = "ALIYUN_CLOUD_FUNCTION_TRANSCODE_CPU"
GPU = "ALIYUN_CLOUD_FUNCTION_TRANSCODE_GPU"


def media_policy(media, target):
    w, h = media["displayWidth"], media["displayHeight"]
    short = min(w, h)
    scale = min(1, target / short) if short else 1
    width, height = (int(value * scale + 0.5) for value in (w, h))
    bitrate = media.get("bitrateBps") or 0
    hevc = media.get("dynamicRange") != "SDR" or (media.get("bitDepth") or 0) > 8
    encode = (hevc or short > target or bool(media.get("rotation"))
              or media.get("sar") not in (None, "1:1") or bitrate > 13_000_000
              or media.get("videoCodec") != "h264"
              or (media.get("hasAudio") and media.get("audioCodec") != "aac")
              or not (media.get("pixFmt") or "").startswith(("nv12", "yuv420p")))
    rate = 4_000_000 if target == 720 else 12_000_000
    if bitrate > 0:
        rate = min(rate, bitrate)
    return dict(outputWidth=width - width % 2, outputHeight=height - height % 2,
                dynamicRange=media.get("dynamicRange"), videoCodec="hevc" if hevc else "h264",
                videoEncoder="hevc_nvenc" if hevc else "h264_nvenc", frameRateMode="preserve",
                segmentType="fmp4" if hevc else "ts", segmentSeconds=6, targetBitrateBps=rate,
                maxBitrateBps=rate // 2 * 3, bufferBits=rate * 3, reencode=bool(encode),
                audioPolicy=dict(mode="encode" if encode else "copy", codec="aac", preserveTracks=True),
                **{k: media.get(k) for k in ("colorPrimaries", "colorTransfer", "colorSpace",
                                             "colorRange", "hdrSideData")})


@dataclass
class CloudTaskSubmission:
    inbox: TaskInbox
    media: CloudMedia
    client: CloudSubmitClient
    objects: CloudObjects
    clock: Callable[[], datetime]
    video_ready: Callable[[str], None]
    bucket: str
    endpoint: str
    callback_url: str
    token: Callable[[int], str]
    jitter: Callable[[], int]

    def prepare(self, operation, video_id, ref_id, source, directory, provider=CPU,
                timeout=300000, siblings=(), **fields):
        now = self.clock()
        task_id = f"fc-{operation}-{ref_id or video_id}"
        attempt = self.token(12)
        payload = dict(schemaVersion=1, taskId=task_id, attemptId=attempt, operation=operation,
                       videoId=video_id, bucket=self.bucket, endpoint=self.endpoint, inputKey=source,
                       callbackUrl=self.callback_url, outputDir=directory, **fields)
        payload["transcodeId"] = ref_id if operation == "TRANSCODE" else None
        return self.inbox.create(dict(_id=task_id, operation=operation, videoId=video_id,
                                      refId=ref_id, attemptId=attempt, attemptCount=1, maxAttempts=2,
                                      provider=provider, status="CREATED", createTime=now, deadline=now,
                                      outputBaseDir=directory, executionTimeoutMs=timeout, payloadSnapshot=payload,
                                      siblingTaskIds=list(siblings)))

    def transcode(self, video_id):
        if not self.media.video_active(video_id):
            return
        source, prefix = self.media.source(video_id)
        if not source:
            return
        self.dispatch(self.prepare("PROBE", video_id, None, source, prefix + "/probe/fc-PROBE-" + video_id))

    def cover(self, video_id):
        if not self.media.video_active(video_id):
            return
        source, prefix = self.media.source(video_id)
        if not source:
            return
        prepared = self.media.prepare_cover(video_id, prefix)
        if prepared is None:
            return
        ref, key = prepared
        self.dispatch(self.prepare("COVER", video_id, ref, source, key.rsplit("/", 1)[0],
                                   imageKey=key, imageFormat="jpg", atSeconds=0))

    def lanes(self, row, media):
        video_id = row["videoId"]
        source = row["payloadSnapshot"]["inputKey"]
        prefix = row["outputBaseDir"].rsplit("/probe/", 1)[0]
        self.media.probe(video_id, media)
        targets = [720, 1080] if min(media["displayWidth"], media["displayHeight"]) >= 1080 else [720]
        plans = []
        duration = media.get("durationMs")
        seconds = 60 if duration is None else duration // 1000
        timeout = min(1740, max(300, 180 + seconds * 4)) * 1000
        for target in targets:
            profile = f"{target}p"
            ref = f"tr_fc_{video_id}_{profile}"
            directory = f"{prefix}/transcode/{ref}"
            key = f"{directory}/{ref}.m3u8"
            policy = media_policy(media, target)
            provider = GPU if policy["reencode"] else CPU
            self.media.prepare_lane(video_id, dict(_id=ref, resolution=profile, sourceKey=source,
                                    m3u8Key=key, provider=provider, currentProvider=provider,
                                    taskId="fc-TRANSCODE-" + ref))
            plans.append((ref, directory, provider, profile, key, policy))
        siblings = ["fc-TRANSCODE-" + p[0] for p in plans]
        rows = [self.prepare("TRANSCODE", video_id, ref, source, directory, provider, timeout, siblings,
                             profile=profile, playlistKey=key, mediaPolicy=policy)
                for ref, directory, provider, profile, key, policy in plans]
        for task in rows:
            self.dispatch(task)

    def dispatch(self, row):
        if not row or row["status"] != "CREATED" or self._discard_deleted(row):
            return
        if any(self.inbox.get(key) is None for key in row.get("siblingTaskIds", ())):
            return
        now = self.clock()
        payload = dict(row["payloadSnapshot"])
        directory = row["outputBaseDir"] + "/attempts/" + row["attemptId"]
        payload.update(attemptId=row["attemptId"], outputDir=directory)
        for key in ("imageKey", "playlistKey"):
            if key in payload:
                payload[key] = directory + "/" + payload[key].rsplit("/", 1)[-1]
        claimed = self.inbox.change(row, dict(status="SUBMITTED", payloadSnapshot=payload,
                                    deadline=now + timedelta(milliseconds=row["executionTimeoutMs"])))
        if not claimed:
            return
        if row["operation"] == "TRANSCODE":
            self.media.playlist(row["refId"], payload["playlistKey"])
        try:
            status, request_id = self.client.submit(row["provider"], payload)
        except (OSError, EOFError):
            return
        if 200 <= status < 300:
            self.inbox.change(claimed, {"fcRequestId": request_id})
        elif status == 429 and (count := (row.get("submitFailures") or 0) + 1) < 30:
            self.inbox.change(claimed, dict(status="RETRY_WAIT", deadline=now + timedelta(minutes=1),
                                            submitFailures=count))
        elif status and status < 500:
            self.failure(claimed, f"FC rejected submission (HTTP {status})", False)

    def failure(self, row, reason, retryable):
        if self._discard_deleted(row):
            return
        now = self.clock()
        if retryable and row["attemptCount"] < row["maxAttempts"]:
            self.inbox.change(row, dict(status="RETRY_WAIT", attemptCount=row["attemptCount"] + 1,
                              attemptId=row["attemptId"] + "-" + self.token(6), errorMessage=reason,
                              deadline=now + timedelta(milliseconds=10000 + self.jitter())))
        else:
            # Persist the projection obligation before touching another collection.
            self.inbox.change(row, dict(status="DEAD", finishTime=now, deadline=now,
                                        errorMessage=reason, failureRecorded=False))
            self.record_failure(self.inbox.get(row["_id"]))

    def record_failure(self, row):
        if row and row["status"] == "DEAD" and not row.get("failureRecorded") and not self._discard_deleted(row):
            self.media.failed(row)
            self.inbox.change(row, {"failureRecorded": True})

    def recover(self, limit=100):
        if limit < 1:
            raise ValueError("Positive scan limit required")
        count = 0
        for row in self.inbox.due(self.clock(), limit):
            count += 1
            if self._discard_deleted(row):
                continue
            status = row["status"]
            if status == "PROCESSING":
                claimed = self.inbox.change(row, {"deadline": self.clock() + timedelta(minutes=5)})
                if claimed:
                    self.register(claimed)
            elif status == "SUBMITTED":
                self.failure(row, "Submission outcome unknown at deadline", False)
            elif status == "DEAD":
                self.record_failure(row)
            else:
                if status == "RETRY_WAIT":
                    row = self.inbox.change(row, {"status": "CREATED", "deadline": self.clock()})
                if row:
                    self.dispatch(row)

        return count

    def callback(self, row, body):
        if row["attemptId"] != body["attemptId"] or row["status"] != "SUBMITTED":
            return 200
        if self._discard_deleted(row):
            return 200
        if body["status"] == "FAILED":
            self.failure(row, body.get("errorMessage") or "cloud task failed",
                         body.get("retryable") not in (False, "false", "0"))
        elif body["status"] == "SUCCEEDED" and (
                body.get("outputManifestKey") == row["payloadSnapshot"]["outputDir"] + "/result.json"):
            claimed = self.inbox.change(row, dict(status="PROCESSING", resultManifestKey=body["outputManifestKey"],
                                                   deadline=self.clock() + timedelta(minutes=5)))
            if claimed:
                self.register(claimed)
        else:
            return 400
        return 200

    def register(self, row):
        if self._discard_deleted(row):
            return
        try:
            manifest = self.objects.manifest(row["resultManifestKey"])
        except (ValueError, OSError):
            manifest = None
        try:
            version = int((manifest or {}).get("schemaVersion") or 0) & 0xffffffff
        except (ValueError, TypeError):
            version = 0
        if version != 1 or any(manifest.get(k) != v for k, v in (
                ("taskId", row["_id"]), ("attemptId", row["attemptId"]), ("operation", row["operation"]))):
            self.failure(row, "Invalid manifest identity", True)
            return
        operation = row["operation"]
        payload = row["payloadSnapshot"]
        if operation == "PROBE":
            media = manifest.get("mediaInfo")
            if not isinstance(media, dict):
                self.failure(row, "Missing probe mediaInfo", True)
                return
            self.lanes(row, media)
        else:
            if operation == "COVER":
                valid = manifest.get("imageKey") == payload["imageKey"] and self.objects.exists(payload["imageKey"])
            elif operation == "TRANSCODE":
                valid = self.objects.validate_playlist(payload["playlistKey"], manifest)
            else:
                valid = False
            if not valid:
                self.failure(row, "Invalid output objects", True)
                return
            self.media.finish(row, manifest)
        self.inbox.change(row, dict(status="SUCCEEDED", finishTime=self.clock()))

    def _discard_deleted(self, row):
        if self.media.video_active(row["videoId"]):
            return False
        self.inbox.change(row, dict(status="DEAD", finishTime=self.clock(), failureRecorded=True,
                                    errorMessage="Video deleted"))
        return True
