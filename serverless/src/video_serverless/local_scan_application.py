"""Explicit single-writer scan entry point for LOCAL video timer/event consumers."""

from dataclasses import dataclass
from typing import Callable

from video_serverless.business.local_output_registration import InvalidLocalOutput, LocalOutputRegistration
from video_serverless.business.video_readiness import VideoReadiness
from video_serverless.ports.video_readiness import ConcurrentStatusChange


@dataclass(frozen=True)
class LocalScanApplication:
    registration: LocalOutputRegistration
    readiness: VideoReadiness
    on_ready: Callable[[str], None]
    atomic_scan: Callable[[str, str | None], dict] | None = None

    def scan(self, video_id: str, file_id: str | None = None):
        if self.atomic_scan is not None:
            return self.atomic_scan(video_id, file_id)
        store = self.registration.store
        video = store.video(video_id)
        if video is None or video.get("transcodeMode") != "LOCAL":
            raise ValueError("Expected a LOCAL video")
        source = None
        if file_id is not None:
            source = store.file(file_id)
            if file_id != video.get("rawFileId") or not source or source.get("videoId") != video_id:
                raise ValueError("Source file does not belong to video")

        ids = tuple(dict.fromkeys(video.get("transcodeIds") or ()))
        lanes = [store.transcode(lane_id) for lane_id in ids]
        if any(lane and lane.get("videoId") != video_id for lane in lanes):
            raise ValueError("Transcode does not belong to video")
        pending = {}
        for lane in lanes:
            if lane is None or lane.get("status") == "FINISHED":
                continue
            if source and lane.get("sourceKey") is not None and lane["sourceKey"] != source.get("key"):
                raise ValueError("Lane source key does not match registered file")
            provider = lane.get("currentProvider")
            if lane.get("provider") != "LOCAL_TRANSCODE" or provider not in (None, "LOCAL_TRANSCODE"):
                continue
            playlist = store.file_by_key(lane["m3u8Key"])
            if playlist and playlist.get("videoId") != video_id:
                raise ValueError("Playlist file belongs to another video")
            if any(row.get("videoId") != video_id for row in store.segments(lane["_id"])):
                raise ValueError("Segment file belongs to another video")
            try:
                self.registration.register(lane)
            except InvalidLocalOutput as error:
                pending[lane["_id"]] = str(error)
                continue
            lane.update(status="FINISHED", finishTime=self.registration.clock())
            store.save_transcode(lane)

        current = video.get("status")
        try:
            status = self.readiness.advance(video_id, ids, current)
        except ConcurrentStatusChange as conflict:
            status = conflict.args[0]
        else:
            if status == "READY" and current != "READY":
                self.on_ready(video_id)

        selected = None
        for cover in store.scan_covers(video_id):
            file = store.file(cover["fileId"])
            if not file or file.get("videoId") != video_id or file.get("key") != cover.get("key"):
                raise ValueError("Cover file does not match registered video and key")
            if cover.get("status") == "READY" and file.get("fileStatus") == "READY":
                selected = cover["_id"]
                continue
            size = self.registration.objects.cover_size(cover["key"]) if cover.get("key") else None
            if size is None or size <= 0:
                pending[cover["_id"]] = "封面缺失或为空"
                continue
            store.finish_scanned_cover(video_id, cover, file, self.registration.clock())
            selected = cover["_id"]
        if selected is not None and selected != video.get("coverId"):
            store.attach_scanned_cover(video_id, selected)
        return {"status": status, "pending": pending}
