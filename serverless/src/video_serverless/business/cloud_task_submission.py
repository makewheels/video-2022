"""Recoverable self-hosted AUTO jobs. Only the CREATED CAS winner may send."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.business.cloud_covers import InvalidCoverOutput, register_fc_cover
from video_serverless.business.paid_task_guard import DispatchResult, PaidState, PaidTaskGuard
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
    guard: PaidTaskGuard | None = None
    retry_accepted_timeouts: bool = False

    def prepare(self, operation, video_id, ref_id, source, directory, provider=CPU,
                timeout=300000, siblings=(), *, youtube_raw_file_id=None, **fields):
        now = self.clock()
        task_id = f"fc-{operation}-{ref_id or video_id}"
        attempt = self.token(12)
        payload = dict(schemaVersion=1, taskId=task_id, attemptId=attempt, operation=operation,
                       videoId=video_id, bucket=self.bucket, endpoint=self.endpoint, inputKey=source,
                       callbackUrl=self.callback_url, outputDir=directory, **fields)
        payload["transcodeId"] = ref_id if operation == "TRANSCODE" else None
        row = dict(_id=task_id, operation=operation, videoId=video_id, refId=ref_id,
                   attemptId=attempt, attemptCount=1, maxAttempts=2, provider=provider, status="CREATED",
                   createTime=now, deadline=now, outputBaseDir=directory, executionTimeoutMs=timeout,
                   payloadSnapshot=payload, siblingTaskIds=list(siblings))
        if youtube_raw_file_id is not None:
            row["youtubeRawFileId"] = youtube_raw_file_id
        if self.guard is not None:
            row.update(self.guard.pending(row))
        return self.inbox.create(row)

    def transcode(self, video_id, *, youtube_raw_file_id=None):
        location = self.media.source(video_id)
        if location is None:
            return
        source, prefix = location
        return self.dispatch(row=self.prepare(
            operation="PROBE", video_id=video_id, ref_id=None, source=source,
            directory=prefix + "/probe/fc-PROBE-" + video_id, youtube_raw_file_id=youtube_raw_file_id,
        ))

    def cover(self, video_id):
        location = self.media.source(video_id)
        if location is None:
            return
        source, prefix = location
        cover = self.media.prepare_cover(video_id, prefix)
        if cover is None:
            return
        ref, key = cover
        return self.dispatch(self.prepare("COVER", video_id, ref, source, key.rsplit("/", 1)[0],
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
            if not self.media.prepare_lane(video_id, dict(
                    _id=ref, resolution=profile, sourceKey=source, m3u8Key=key, provider=provider,
                    currentProvider=provider, taskId="fc-TRANSCODE-" + ref)):
                return
            plans.append((ref, directory, provider, profile, key, policy))
        siblings = ["fc-TRANSCODE-" + p[0] for p in plans]
        rows = [self.prepare("TRANSCODE", video_id, ref, source, directory, provider, timeout, siblings,
                             profile=profile, playlistKey=key, mediaPolicy=policy)
                for ref, directory, provider, profile, key, policy in plans]
        for task in rows:
            self.dispatch(task)

    def dispatch(self, row):
        guard = self.guard
        if guard is not None:
            if not row or not all(row.get(key) for key in ("_id", "status", "attemptId", "videoId")):
                return DispatchResult.INVALID_STATE
            if row.get("paidState") in (PaidState.SENDING, PaidState.UNKNOWN):
                return DispatchResult.IN_PROGRESS
        if not row or row["status"] != "CREATED" or not self.media.active(row["videoId"]):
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
        fields = dict(status="SUBMITTED", payloadSnapshot=payload,
                      deadline=now + timedelta(milliseconds=row["executionTimeoutMs"]))
        if guard is not None:
            if "paidState" not in row:
                # CREATED rows from before the rollout have never claimed a send.
                row = self.inbox.change(row, guard.pending(row))
                if row is None:
                    return DispatchResult.IN_PROGRESS
            claimed = guard.claim(row, fields)
            if isinstance(claimed, DispatchResult):
                return claimed
        else:
            claimed = self.inbox.change(row, fields)
        if not claimed:
            return
        if row["operation"] == "TRANSCODE":
            self.media.playlist(row["refId"], payload["playlistKey"])
        return self._send(claimed, payload, now)

    def _send(self, claimed, payload, now):
        guard = self.guard
        try:
            status, request_id = self.client.submit(claimed["provider"], payload)
        except (OSError, EOFError):
            if guard is not None:
                guard.unknown(claimed)
                return PaidState.UNKNOWN
            return
        if 200 <= status < 300:
            if guard is not None:
                guard.accepted(claimed, request_id)
                return PaidState.ACCEPTED
            self.inbox.change(claimed, {"fcRequestId": request_id})
        elif status == 429 and (count := (claimed.get("submitFailures") or 0) + 1) < 30:
            fields = dict(status="RETRY_WAIT", deadline=now + timedelta(minutes=1), submitFailures=count)
            if guard is not None:
                fields.update(guard.fields(claimed, PaidState.FAILED))
            self.inbox.change(claimed, fields)
            if guard is not None:
                return PaidState.FAILED
        elif status and status < 500:
            fields = {} if guard is None else guard.fields(claimed, PaidState.FAILED)
            self.failure(claimed, f"FC rejected submission (HTTP {status})", False, fields)
            if guard is not None:
                return PaidState.FAILED
        elif guard is not None:
            guard.unknown(claimed)
            return PaidState.UNKNOWN

    def failure(self, row, reason, retryable, acceptance=None):
        now = self.clock()
        fields = acceptance or {}
        if retryable and row["attemptCount"] < row["maxAttempts"]:
            return self.inbox.change(row, fields | dict(
                status="RETRY_WAIT", attemptCount=row["attemptCount"] + 1,
                attemptId=row["attemptId"] + "-" + self.token(6), errorMessage=reason,
                deadline=now + timedelta(milliseconds=10000 + self.jitter())))
        # Persist the projection obligation before touching another collection.
        dead = self.inbox.change(row, fields | dict(status="DEAD", finishTime=now, deadline=now,
                                                   errorMessage=reason, failureRecorded=False))
        if dead:
            self.record_failure(dead)
        return dead

    def record_failure(self, row):
        if row["status"] == "DEAD" and not row.get("failureRecorded"):
            self.media.failed(row)
            self.inbox.change(row, {"failureRecorded": True})

    def recover(self, limit=100):
        if limit is not None and limit < 1:
            raise ValueError("Positive scan limit required")
        count = 0
        errors = []
        for row in self.inbox.due(self.clock(), limit):
            try:
                self._recover_row(row)
            except Exception as error:
                errors.append(error)
            count += 1
        if errors:
            raise ExceptionGroup("Cloud task inbox recovery failed", errors)
        return count

    def _recover_row(self, row):
        if not self.media.active(row["videoId"]):
            return
        status = row["status"]
        if status == "PROCESSING":
            claimed = self.inbox.change(row, {"deadline": self.clock() + timedelta(minutes=5)})
            if claimed:
                self.register(row=claimed)
        elif status == "SUBMITTED":
            if self.guard is None:
                self.failure(row=row, reason="Submission outcome unknown at deadline", retryable=False)
            elif self.guard.reconcile(row) is False:
                self.failure(row=row, reason="Accepted cloud task deadline expired",
                             retryable=self.retry_accepted_timeouts)
        elif status == "DEAD":
            self.record_failure(row=row)
        else:
            if status == "RETRY_WAIT":
                fields = {"status": "CREATED", "deadline": self.clock()}
                if self.guard is not None:
                    fields.update(self.guard.pending(row))
                row = self.inbox.change(row, fields)
            if row:
                self.dispatch(row=row)

    def callback(self, row, body):
        while row and row["attemptId"] == body["attemptId"] and row["status"] == "SUBMITTED":
            if not self.media.active(row["videoId"]):
                break
            fields = {} if self.guard is None else self.guard.fields(row, PaidState.ACCEPTED)
            if body["status"] == "FAILED":
                changed = self.failure(row, body.get("errorMessage") or "cloud task failed",
                                       body.get("retryable") not in (False, "false", "0"), fields)
            elif body["status"] == "SUCCEEDED" and (
                    body.get("outputManifestKey") == row["payloadSnapshot"]["outputDir"] + "/result.json"):
                changed = self.inbox.change(row, fields | dict(
                    status="PROCESSING", resultManifestKey=body["outputManifestKey"],
                    deadline=self.clock() + timedelta(minutes=5)))
                if changed:
                    self.register(changed)
            else:
                return 400
            if changed or self.guard is None:
                break
            # A send result or a lookup may have changed the paid lease during the callback.
            current = self.inbox.get(row["_id"])
            if not current or current.get("paidRevision") == row.get("paidRevision"):
                break
            row = current
        return 200

    def register(self, row):
        if not self.media.active(row["videoId"]):
            return
        try:
            manifest = self.objects.manifest(row["resultManifestKey"])
        except (ValueError, OSError):
            manifest = None
        try:
            version = int(manifest.get("schemaVersion") or 0) & 0xffffffff if isinstance(manifest, dict) else 0
        except (ValueError, TypeError, OverflowError):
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
        elif operation == "COVER":
            try:
                register_fc_cover(self.media.cover_records(), self.objects, row, manifest, self.clock)
            except InvalidCoverOutput as error:
                self.failure(row, str(error), True)
                return
            except OSError:
                # The PROCESSING lease allows retrying registration with the same paid result.
                return
        elif operation == "TRANSCODE":
            if not self.objects.validate_playlist(payload["playlistKey"], manifest):
                self.failure(row, "Invalid output objects", True)
                return
            self.media.finish(row, manifest)
        else:
            self.failure(row, "Invalid output objects", True)
            return
        self.inbox.change(row, dict(status="SUCCEEDED", finishTime=self.clock()))
