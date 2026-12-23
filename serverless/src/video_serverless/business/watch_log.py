"""Legacy watch counter/event ordering, including both IP lookups and partial failures."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable

from video_serverless.ports.watch_log import IpLocations, WatchEvent, WatchLogStore, WatchVisit


@dataclass(frozen=True)
class WatchLogs:
    store: WatchLogStore
    locations: IpLocations
    clock: Callable[[], datetime]
    notify: Callable[[str | None, int, WatchEvent], None] | None = None
    fc_watch: bool = False
    atomic_watch: bool = False

    def add(self, visit: WatchVisit, requested_status: str) -> int:
        # Includes the controller's existence check before the service's dedup query.
        if not self.store.video_exists(visit.video_id):
            return 22
        return self.record(visit, requested_status)

    def record(self, visit: WatchVisit, requested_status: str) -> int:
        """Service operation after the controller's separate existence check."""
        if self.store.duplicate(visit.video_id, visit.session_id, requested_status):
            return 0
        video = self.store.video(visit.video_id)
        if video is None:
            return 22
        ready = requested_status == video.status == "READY"
        claim = self.fc_watch and ready
        count = None
        if requested_status == "READY" and not claim:
            count = self.store.increment(visit.video_id)
        now = self.clock()
        info = self.locations.lookup(visit.ip)
        event = WatchEvent(replace(visit, video_id=video.id), video.status, now, info)
        if claim and self.atomic_watch:
            count = self.store.count_once(event)
            if count is None:
                return 0
        elif claim:
            # Concurrent FC invocations must win the same visit before counting or sending.
            if not self.store.save_once(event):
                return 0
            count = self.store.increment(visit.video_id)
        else:
            self.store.save(event)
        # The legacy second lookup is for log output but its failure still affects the response.
        logged_info = self.locations.lookup(visit.ip)
        if logged_info is None:
            raise ValueError("Legacy watch log IP output cannot dereference null")
        if ready and count is not None and self.notify is not None:
            try:
                self.notify(video.title, count, event)
            except Exception:
                # Exceptions can include credentials or response content.
                pass
        return 0
