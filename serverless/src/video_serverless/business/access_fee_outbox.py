"""Accept signed redirects durably and deliver their access log and fee on recovery."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from hashlib import sha256
from json import dumps

from video_serverless.business.access_fees import calculate_access_fee
from video_serverless.ports.access_fee_outbox import AccessFeeOutboxStore
from video_serverless.ports.playback_signatures import AccessClaim

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def window_access_id(ip: str, file_id: str, instant: datetime) -> str:
    minute = (instant - _EPOCH) // timedelta(minutes=1)
    identity = dumps((ip, file_id, minute), separators=(",", ":")).encode()
    return sha256(identity).hexdigest()


@dataclass(frozen=True)
class AccessFeeOutbox:
    store: AccessFeeOutboxStore
    clock: Callable[[], datetime]
    billing_timezone: tzinfo
    access_id: Callable[[str, str, datetime], str] = window_access_id
    max_attempts: int = 3

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Positive access fee attempt budget required")

    def record(self, claim: AccessClaim, ip: str, key: str) -> str:
        if not ip or not claim.file_id:
            raise ValueError("Access accounting requires a client address and file ID")
        now = self.clock()
        if now.utcoffset() is None:
            raise ValueError("The access fee clock must return a timezone-aware datetime")
        instant = now.astimezone(UTC)
        access_id = self.access_id(ip, claim.file_id, instant)
        if self.store.get(access_id) is None:
            snapshot = self.store.snapshot(claim, key)
            size = snapshot.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or not -(2**63) <= size < 2**63:
                raise ValueError("File access size must be a signed 64-bit integer")
            log = snapshot | {
                "id": access_id, "accessId": access_id, "createTime": instant, "ip": ip,
                "clientId": claim.client_id, "sessionId": claim.session_id, "videoId": claim.video_id,
            }
            self.store.enqueue({
                "_id": access_id, "accessId": access_id, "status": "pending", "attempts": 0, "lastError": None,
                "log": log, "billingOffset": int(now.astimezone(self.billing_timezone).utcoffset().total_seconds()),
                "updatedAt": instant,
            })
        return access_id

    def recover(self, limit=100):
        if type(limit) is not int or limit < 1:
            raise ValueError("Positive access fee scan limit required")
        counts = {"done": 0, "pending": 0, "failed": 0}
        for row in self.store.pending(limit):
            status = self._deliver(row)
            if status is not None:
                counts[status] += 1
        return counts

    def _deliver(self, row):
        completion_fields = {}
        try:
            log = row["log"]
            self.store.save_log(log)
            billing_zone = timezone(timedelta(seconds=row["billingOffset"]))
            fee = calculate_access_fee(log, billing_zone) | {
                "key": log["key"], "fileSize": log["size"], "storageClass": log.get("storageClass"),
                "feeType": "OSS_ACCESS", "feeTypeName": "OSS访问文件", "feeStatus": "CREATED",
                "createTime": log["createTime"], "updateTime": log["createTime"],
            }
            self.store.save_fee(fee)
        except Exception as error:
            attempts = row["attempts"] + 1
            status = "failed" if attempts >= self.max_attempts else "pending"
            last_error = f"{type(error).__name__}: {error}"[:500]
            # Verify both writes before making the last attempt terminal. A read error leaves it pending.
            if status == "pending" or not self.store.delivered(access_id=row["_id"]):
                fields = {"attempts": attempts, "status": status, "lastError": last_error, "updatedAt": self.clock()}
                return status if self.store.change(row, fields) else None
            completion_fields["lastError"] = last_error

        # A concurrent failure can advance the revision while both writes succeed.
        # Confirm delivery against the latest state without replaying either insert.
        while row is not None and row["status"] != "done":
            fields = {
                "attempts": min(row["attempts"] + 1, self.max_attempts),
                "status": "done", "updatedAt": self.clock(),
            } | completion_fields
            if self.store.change(row, fields):
                return "done"
            row = self.store.get(row["_id"])
            completion_fields = {}
        return None
