from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from video_serverless import backend_fc
from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
from video_serverless.adapters.mongo_file_redirects import MongoFileRedirectKeys
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.access_fee_outbox import window_access_id
from video_serverless.business.file_access import FileRedirects
from video_serverless.ports.playback_signatures import AccessClaim
from video_serverless.ports.request_identity import RequestMetadata

NOW = datetime(2026, 12, 12, 23, 59, 59, tzinfo=UTC)
ZONE = timezone(timedelta(hours=8))
IP = "192.0.2.1"
FILE = ObjectId("63627b7e66445c2fe81c648a")
LANE = ObjectId("63627b7e66445c2fe81c648b")
URL = "https://example.invalid/segment.ts"
CLAIM = AccessClaim("video", "client", "session", "480p", str(FILE), str(int(NOW.timestamp()) * 1000), "nonce")
EVENT = {"action": "access-fee-recover"}


class Collection:
    def __init__(self, rows=()):
        self.rows = {row["_id"]: row.copy() for row in rows}
        self.writes = Counter()
        self.before_insert = None
        self.after_insert = None
        self.before_update = None

    def find_one(self, query, projection=None):
        return next(iter(self.find(query)), None)

    def find(self, query):
        return Cursor(row.copy() for row in self.rows.values()
                      if all(row.get(field) == value for field, value in query.items()))

    def insert_one(self, row):
        self.writes["insert"] += 1
        if self.before_insert:
            self.before_insert(row)
        if row["_id"] in self.rows:
            raise DuplicateKeyError("duplicate key")
        self.rows[row["_id"]] = row.copy()
        if self.after_insert:
            self.after_insert(row)

    def update_one(self, query, update):
        self.writes["update"] += 1
        if self.before_update:
            self.before_update(query, update)
        if not (row := self.find_one(query)):
            return SimpleNamespace(matched_count=0)
        self.rows[row["_id"]].update(update["$set"])
        return SimpleNamespace(matched_count=1)


class Cursor(list):
    def sort(self, fields):
        return Cursor(sorted(self, key=lambda row: tuple(row[field] for field, _ in fields)))

    def limit(self, count):
        return self[:count]


@pytest.fixture
def access():
    collections = {
        "tsFile": Collection([{
            "_id": FILE, "key": "segment.ts", "size": 2**30, "storageClass": "Standard",
            "transcodeId": str(LANE), "videoId": "source-video",
        }]),
        "transcode": Collection([{"_id": LANE, "resolution": "720p"}]),
        "video": Collection([{"_id": "video", "ownerId": "owner", "uploaderId": "uploader"}]),
        "exceptionLog": Mock(),
    }
    database = Mock()
    database.get_collection.side_effect = lambda name, **opts: collections.setdefault(name, Collection())
    clock = Mock(return_value=NOW)
    urls = Mock()
    urls.sign.return_value = URL
    signatures = HmacAccessSignatures("test-key", lambda: int(NOW.timestamp()) * 1000)
    redirects = FileRedirects(MongoFileRedirectKeys(lambda: database), urls, signatures)
    app = build_backend_application(lambda: database, urls, profile="prod", local_clock=clock, display_timezone=ZONE,
                                    worker=1, datacenter=1, file_redirects=redirects, access_fee_outbox=True)
    database.get_collection.assert_not_called()

    def request(*, ip=IP, nonce=CLAIM.nonce, invalid=False):
        claim = AccessClaim(CLAIM.video_id, CLAIM.client_id, CLAIM.session_id, CLAIM.resolution,
                            CLAIM.file_id, CLAIM.timestamp, nonce)
        query = dict(videoId=claim.video_id, clientId=claim.client_id, sessionId=claim.session_id,
                     resolution=claim.resolution, fileId=claim.file_id, timestamp=claim.timestamp,
                     nonce=claim.nonce, sign="invalid" if invalid else signatures.sign(claim))
        return app.dispatch(RequestMetadata("GET", "/file/access", "https://test.invalid/file/access",
                                            ip, (("X-Forwarded-For", "192.0.2.2"),),
                                            tuple(query.items()))).response

    return SimpleNamespace(
        app=app, clock=clock, request=request, urls=urls, database=database,
        outbox=database.get_collection("accessFeeOutbox"), log=database.get_collection("fileAccessLog"),
        fee=database.get_collection("ossAccessFee"), access_id=window_access_id(IP, str(FILE), NOW),
    )


def test_redirect_persists_pending_then_private_event_delivers_original_attribution_and_price(access, monkeypatch):
    response = access.request()
    assert response.status == 302 and response.headers["Location"] == URL
    row = access.outbox.rows[access.access_id]
    assert (row["status"], row["attempts"], row["lastError"]) == ("pending", 0, None)
    assert not access.log.writes and not access.fee.writes
    access.database.get_collection("video").rows["video"]["ownerId"] = "new-owner"
    access.database.get_collection("tsFile").rows[FILE]["size"] = 1
    access.clock.return_value += timedelta(seconds=2)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: SimpleNamespace(application=access.app))
    assert backend_fc.handler({"triggerName": "timer", "payload": EVENT}, None) == {
        "done": 1, "pending": 0, "failed": 0,
    }
    log, fee = access.log.rows[access.access_id], access.fee.rows[access.access_id]
    assert log["ip"] == IP and log["resolution"] == "720p" and log["clientId"] == "client"
    assert log["createTime"] == fee["billTime"] == NOW
    assert fee["updateTime"] == fee["createTime"] == NOW
    assert log["size"] == fee["fileSize"] == 2**30
    for field in ("_id", "accessId", "videoId", "fileId", "userId"):
        assert fee[field] == log[field]
    assert (fee["userId"], fee["videoId"], fee["feeStatus"]) == ("owner", "video", "CREATED")
    assert fee["feePrice"].to_decimal().quantize(Decimal("0.01")) == Decimal("0.25")
    assert (row["status"], row["attempts"]) == ("done", 1)


def fail_write(_):
    raise OSError("fee store unavailable")


def test_fee_failure_after_response_recovers_with_evidence(access):
    assert access.request().status == 302
    access.fee.before_insert = fail_write
    assert access.app.handle_event(EVENT) == {"done": 0, "pending": 1, "failed": 0}
    row = access.outbox.rows[access.access_id]
    assert (row["status"], row["attempts"], row["lastError"]) == ("pending", 1, "OSError: fee store unavailable")
    assert access.log.writes == {"insert": 1} and not access.fee.rows
    access.fee.before_insert = None
    assert access.app.handle_event(EVENT)["done"] == 1
    assert (row["status"], row["attempts"]) == ("done", 2)
    assert row["lastError"] == "OSError: fee store unavailable"
    assert access.log.writes == {"insert": 1} and len(access.fee.rows) == 1


def test_same_window_duplicate_and_event_replay_only_write_each_row_once(access):
    assert access.request().status == 302
    assert access.request(nonce="different-signed-claim").status == 302
    assert access.app.handle_event(EVENT)["done"] == 1
    assert access.request().status == 302
    assert access.app.handle_event(EVENT)["done"] == 0
    assert access.outbox.writes == {"insert": 1, "update": 1}
    assert access.log.writes == access.fee.writes == {"insert": 1}


def test_new_ip_or_minute_creates_a_new_access(access):
    assert access.request().status == access.request(ip="192.0.2.3").status == 302
    access.clock.return_value += timedelta(seconds=1)
    assert access.request().status == 302
    assert len(access.outbox.rows) == 3
    assert window_access_id(IP, "different-file", NOW) != access.access_id


class ProcessKilled(BaseException):
    pass


@pytest.mark.parametrize("stage", ["before-log", "before-fee", "after-fee"])
def test_recovery_after_interruption(access, stage):
    assert access.request().status == 302

    def crash(_):
        raise ProcessKilled()

    collection, hook = {
        "before-log": (access.log, "before_insert"),
        "before-fee": (access.fee, "before_insert"),
        "after-fee": (access.fee, "after_insert"),
    }[stage]
    setattr(collection, hook, crash)
    with pytest.raises(ProcessKilled):
        access.app.handle_event(EVENT)
    assert access.outbox.rows[access.access_id]["status"] == "pending"
    assert bool(access.fee.rows) == (stage == "after-fee")
    if stage == "after-fee":
        charged_at = NOW + timedelta(days=1)
        access.fee.rows[access.access_id].update(feeStatus="CHARGED", billId="existing-bill", updateTime=charged_at)
    setattr(collection, hook, None)
    assert access.app.handle_event(EVENT)["done"] == 1
    assert set(access.log.rows) == set(access.fee.rows) == {access.access_id}
    assert access.log.writes["insert"] == (2 if stage == "before-log" else 1)
    assert access.fee.writes["insert"] == (2 if stage == "before-fee" else 1)
    if stage == "after-fee":
        fee = access.fee.rows[access.access_id]
        assert (fee["feeStatus"], fee["billId"], fee["updateTime"]) == ("CHARGED", "existing-bill", charged_at)


def test_fee_acknowledgement_lost_after_insert(access):
    assert access.request().status == 302
    access.fee.after_insert = fail_write
    assert access.app.handle_event(EVENT)["pending"] == 1
    access.fee.after_insert = None
    assert access.app.handle_event(EVENT)["done"] == 1
    assert access.fee.writes == {"insert": 1}


@pytest.mark.parametrize("confirmation_available", [True, False])
def test_last_attempt_confirms_committed_fee_despite_lost_acknowledgement(access, confirmation_available):
    assert access.request().status == 302
    access.fee.before_insert = fail_write
    for _ in range(2):
        assert access.app.handle_event(EVENT)["pending"] == 1

    find_fee = access.fee.find_one

    def lose_acknowledgement(row):
        if not confirmation_available:
            access.fee.find_one = lambda *args: fail_write(row)
        fail_write(row)

    access.fee.before_insert = None
    access.fee.after_insert = lose_acknowledgement
    row = access.outbox.rows[access.access_id]
    if not confirmation_available:
        with pytest.raises(OSError, match="fee store unavailable"):
            access.app.handle_event(EVENT)
        assert (row["status"], row["attempts"]) == ("pending", 2)
        access.fee.find_one = find_fee
    assert access.app.handle_event(EVENT) == {"done": 1, "pending": 0, "failed": 0}
    assert (row["status"], row["attempts"], row["lastError"]) == ("done", 3, "OSError: fee store unavailable")
    assert set(access.log.rows) == set(access.fee.rows) == {access.access_id}
    assert access.app.handle_event(EVENT) == {"done": 0, "pending": 0, "failed": 0}
    assert access.log.writes == {"insert": 1}
    assert access.fee.writes == {"insert": 3}


def test_last_failure_stops_automatic_recovery(access):
    assert access.request().status == 302
    access.fee.before_insert = fail_write
    for expected in ("pending", "pending", "failed"):
        assert access.app.handle_event(EVENT)[expected] == 1
    assert access.app.handle_event(EVENT) == {"done": 0, "pending": 0, "failed": 0}
    row = access.outbox.rows[access.access_id]
    assert (row["status"], row["attempts"], row["lastError"]) == ("failed", 3, "OSError: fee store unavailable")
    assert access.fee.writes == {"insert": 3}
    assert access.outbox.writes == {"insert": 1, "update": 3}


def test_no_pending_items_call_no_write_interfaces(access):
    assert access.app.handle_event(EVENT) == {"done": 0, "pending": 0, "failed": 0}
    assert not any(collection.writes for collection in (access.outbox, access.log, access.fee))
    assert access.database.get_collection.call_args.kwargs["read_concern"].level == "majority"
    assert access.database.get_collection.call_args.kwargs["write_concern"].document == {"w": "majority"}


@pytest.mark.parametrize("failure", ["signature", "missing", "signer", "outbox"])
def test_only_prepared_redirects_with_durable_outbox_can_return_302(access, failure):
    if failure == "missing":
        access.database.get_collection("tsFile").rows.clear()
    elif failure == "signer":
        access.urls.sign.side_effect = OSError("signer unavailable")
    elif failure == "outbox":
        access.outbox.before_insert = fail_write
    assert access.request(invalid=failure == "signature").status != 302
    assert not access.outbox.rows and not access.log.writes and not access.fee.writes


def test_concurrent_insert_and_outcome_keep_one_log_and_fee(access):
    assert access.request().status == 302

    def concurrent_delivery(_):
        access.log.before_insert = None
        assert access.app.handle_event(EVENT)["done"] == 1

    access.log.before_insert = concurrent_delivery
    assert access.app.handle_event(EVENT)["done"] == 0
    assert access.log.writes == {"insert": 2}  # The losing attempt hits Mongo's unique key.
    assert access.fee.writes == {"insert": 1}
    assert set(access.log.rows) == set(access.fee.rows) == {access.access_id}
    assert access.outbox.writes == {"update": 2, "insert": 1}
    assert access.outbox.rows[access.access_id]["attempts"] == 1
