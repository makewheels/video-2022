"""Save heartbeat before progress, retaining partial writes and request-local identity."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable

from video_serverless.business.progress import ProgressUpdates
from video_serverless.ports.heartbeat import Heartbeat, HeartbeatStore
from video_serverless.ports.progress import ProgressHeartbeat
from video_serverless.ports.users import UserSnapshot


@dataclass(frozen=True)
class Heartbeats:
    store: HeartbeatStore
    progress: ProgressUpdates
    clock: Callable[[], datetime]

    def add(self, heartbeat: Heartbeat, user: UserSnapshot | None = None) -> None:
        saved = replace(heartbeat, viewer_id=heartbeat.viewer_id if user is None else user.id, created_at=self.clock())
        self.store.save(saved)
        status, position = saved.player_status, saved.player_time
        # WatchRepository sends whole seconds. Preserve the original heartbeat.
        if saved.player_provider == "ANDROID_EXOPLAYER" and status == "PLAYING" and position is not None:
            if not 0 <= position <= (2**63 - 1) // 1000:
                return
            status, position = "playing", position * 1000
        self.progress.update(ProgressHeartbeat(saved.video_id, saved.viewer_id, saved.client_id,
                                              saved.session_id, position, status))
