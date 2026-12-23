import hmac
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
from test_developer_apps import LEGACY, call
from test_developer_webhooks import PING, application
from test_openapi_webhooks import APP_A, HOOK, NOW, Database, WebhookCollection

from video_serverless.adapters.openapi_webhook_delivery import build_event_publisher, build_webhook_delivery

EVENT = "video.deleted"
URL = "https://example.invalid/hook"
KEY = "测试-key"


class DeliveryCollection(WebhookCollection):
    def update_one(self, query, update, *, upsert):
        assert upsert and query.keys() == {"_id"} and update.keys() == {"$setOnInsert"}
        if self.find_one(query) is None:
            self.docs.append({**query, **update["$setOnInsert"]})

    def create_index(self, key, *, name):
        assert key == [("deliveryKind", 1), ("status", 1), ("deadline", 1)]

    def find(self, query, projection=None):
        query = query.copy()
        deadlines = query.pop("deadline", None)
        rows = super().find(query, projection)
        if deadlines is None or not isinstance(deadlines, dict):
            return Cursor(row.copy() for row in rows if deadlines is None or row.get("deadline") == deadlines)
        assert deadlines.keys() == {"$lte"}
        return Cursor(row.copy() for row in rows if row.get("deadline") and row["deadline"] <= deadlines["$lte"])

    def find_one_and_update(self, query, changes, *, return_document):
        assert return_document
        found = self.find_one(query)
        if found is None:
            return None
        row = next(row for row in self.docs if row["_id"] == found["_id"])
        row.update(changes["$set"])
        for name in changes.get("$unset", {}):
            row.pop(name, None)
        return row.copy()


class Cursor(list):
    def sort(self, key, direction):
        assert direction == 1
        return Cursor(sorted(self, key=lambda row: row[key]))

    def limit(self, size):
        return self[:size]


class Clock:
    now = NOW

    def __call__(self):
        return self.now

    def advance(self, *, seconds=0, milliseconds=0):
        self.now += timedelta(seconds=seconds, milliseconds=milliseconds)


@pytest.fixture
def isolated():
    db = Database()
    db["webhookDelivery"] = DeliveryCollection()
    db["webhookConfig"] = WebhookCollection()
    db["webhookConfig"].docs.append({
        "_id": HOOK, "appId": str(APP_A), "status": "active", "url": URL, "events": [EVENT], "secret": KEY,
    })
    db["video"].docs.append({"_id": "视频", "apiAppId": str(APP_A)})
    clock = Clock()

    def build(send):
        return build_webhook_delivery(lambda: db, enabled=True, clock=clock, send=send)

    return db, clock, build


def publish(db, clock, worker):
    publisher = build_event_publisher(lambda: db, clock=clock, delivery=worker)
    publisher.publish_video_deleted("视频")


def test_recovery_default_is_disabled():
    database = Mock(side_effect=AssertionError("must stay disabled"))
    assert build_webhook_delivery(database) is None
    database.assert_not_called()


def test_recovery_requires_explicit_sender_and_exclusive_publisher():
    database = Mock(side_effect=AssertionError("composition should be lazy"))
    with pytest.raises(ValueError, match="injected clock and sender"):
        build_webhook_delivery(database, enabled=True, clock=Clock())
    clock, send = Clock(), Mock()
    worker = build_webhook_delivery(database, enabled=True, clock=clock, send=send)
    with pytest.raises(ValueError, match="one webhook delivery owner"):
        build_event_publisher(database, clock=clock, delivery=worker, send=send)
    database.assert_not_called()
    send.assert_not_called()


def test_openapi_restart_retries_the_exact_signed_body_and_dead_letters(isolated):
    db, clock, build = isolated
    send = Mock(side_effect=[(503, "retry"), OSError("offline"), (302, None), (429, None), (500, "final")])
    publish(db, clock, build(send))
    send.assert_not_called()
    history = db["webhookDelivery"].docs
    old_record = {"_id": "java-row", "status": "pending", "webhookConfigId": HOOK, "attemptCount": 0}
    history.append(old_record.copy())
    assert KEY not in repr(history)

    for attempt, wait in enumerate((2, 4, 8, 16, 0), 1):
        assert build(send).recover() == 1
        assert history[0]["attemptCount"] == attempt
        assert send.call_count == attempt
        if wait:
            clock.advance(seconds=wait, milliseconds=-1)
            assert build(send).recover() == 0
            clock.advance(milliseconds=1)

    body = '{"data":{"videoId":"视频"},"event":"video.deleted","timestamp":1704164645000}'.encode()
    digest = hmac.digest(KEY.encode(), body, "sha256").hex()
    assert all(call.args == (URL, body, {"Content-Type": "application/json", "X-Webhook-Event": EVENT,
                                          "X-Webhook-Signature": "sha256=" + digest})
               and call.kwargs == {"connect_timeout": 10, "request_timeout": 15} for call in send.call_args_list)
    assert history[0]["status"] == "failed" and history[0]["deadLetter"]["time"] == clock()
    assert history[0]["httpStatusCode"] == 500 and history[0]["responseBody"] == "final"
    assert "signature" not in history[0] and "url" not in history[0]
    assert history[1] == old_record
    assert build(send).recover() == 0


def test_developer_authorized_ping_is_durable_and_attempted_once(isolated):
    db, clock, build = isolated
    send = Mock(return_value=(503, "unavailable"))
    app = application(build(send).post_developer)
    settings = {"webhookUrl": URL, "webhookEvents": ["test.ping"]}
    assert json.loads(call(app, LEGACY[2], json=settings).body)["code"] == 0
    assert json.loads(call(app, PING, "failure").body)["code"] == 1
    assert not db["webhookDelivery"].docs
    assert json.loads(call(app, PING).body) == PING["success"]["response"]["body"]
    send.assert_not_called()
    assert build(send).recover() == 1
    url, body, headers = send.call_args.args
    assert url == URL
    assert body == (b'{"data":{"message":"This is a test webhook event"},"appId":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",'
                    b'"event":"test.ping","timestamp":1704164645000}')
    assert headers["X-Webhook-Signature"] == (
        "sha256=94a386a69d25c782a40ae80955c927d41cd8aee5e17b382945808613ad650d90")
    row = db["webhookDelivery"].docs[0]
    assert row["status"] == "failed" and row["httpStatusCode"] == 503
    assert row["deadLetter"] and "webhookConfigId" not in row
    clock.advance(seconds=1000)
    assert build(send).recover() == 0 and send.call_count == 1


@pytest.mark.parametrize("other_worker_recovers", [False, True])
def test_duplicate_claim_and_late_response_do_not_resend_or_overwrite(isolated, other_worker_recovers):
    db, clock, build = isolated
    other_send = Mock(side_effect=AssertionError("unexpected duplicate send"))
    other = build(other_send)

    def send(*args, **kwargs):
        assert other.recover() == 0
        clock.advance(seconds=300)
        if other_worker_recovers:
            assert other.recover() == 1
        return 204, None

    primary = build(Mock(side_effect=send))
    publish(db, clock, primary)
    primary.recover()
    other.recover()
    row = db["webhookDelivery"].docs[0]
    assert row["status"] == "failed" and row["attemptCount"] == 1
    assert row["deadLetter"]["reason"] == "Delivery outcome unknown"
    assert "httpStatusCode" not in row
    other_send.assert_not_called()


def test_success_and_stale_scan_item_are_not_replayed(isolated):
    db, clock, build = isolated
    send = Mock(return_value=(204, None))
    publish(db, clock, build(send))
    first, second = build(send), build(send)
    stale = next(iter(second.store.due_deliveries(clock(), 1)))
    assert first.recover() == 1
    assert not second.process(stale)
    assert second.recover() == 0 and send.call_count == 1
    assert db["webhookDelivery"].docs[0]["status"] == "success"


def test_crash_after_claim_is_dead_lettered_on_restart(isolated):
    db, clock, build = isolated
    send = Mock(side_effect=SystemExit)
    primary = build(send)
    publish(db, clock, primary)
    with pytest.raises(SystemExit):
        primary.recover()
    clock.advance(seconds=59)
    assert build(send).recover() == 0
    clock.advance(seconds=1)
    assert build(send).recover() == 1
    row = db["webhookDelivery"].docs[0]
    assert row["attemptCount"] == 1 and row["status"] == "failed"
    assert row["deadLetter"]["reason"] == "Delivery outcome unknown"
    send.assert_called_once()


def test_claim_returned_after_lease_expired_cannot_start_sending(isolated, monkeypatch):
    db, clock, build = isolated
    send = Mock(return_value=(204, None))
    worker = build(send)
    publish(db, clock, worker)
    change_delivery = worker.store.change_delivery

    def slow_ack(observed, fields):
        changed = change_delivery(observed, fields)
        if fields.get("leased"):
            clock.advance(seconds=60)
        return changed

    monkeypatch.setattr(worker.store, "change_delivery", slow_ack)
    assert worker.recover() == 1
    send.assert_not_called()
    assert db["webhookDelivery"].docs[0]["status"] == "failed"


def test_upload_replay_fills_missing_subscription_without_resetting_success(isolated):
    db, clock, build = isolated
    event = "video.upload.completed"
    config = db["webhookConfig"].docs[0]
    config["events"] = [event]
    queue = db["webhookDelivery"]
    send = Mock(return_value=(200, "ok"))

    def upload(video_id):
        publisher = build_event_publisher(lambda: db, clock=clock, delivery=build(send))
        publisher.publish_video_upload_completed(video_id, "u")

    upload("视频")
    assert build(send).recover() == 1
    first = queue.docs[0].copy()
    assert first["status"] == "success"
    clock.advance(seconds=10)
    db["webhookConfig"].docs.append({**config, "_id": "second"})
    upload("视频")
    assert len(queue.docs) == 2
    assert queue.docs[0] == first
    assert queue.docs[1]["webhookConfigId"] == "second"
    pending = queue.docs[1].copy()
    clock.advance(seconds=1)
    upload("视频")
    assert queue.docs == [first, pending]
    db["video"].docs.append({"_id": "other", "apiAppId": str(APP_A)})
    upload("other")
    assert build(send).recover() == 3
    assert send.call_count == 4


def test_upload_retries_partial_enqueue_after_write_error(isolated, monkeypatch):
    db, clock, build = isolated
    config = db["webhookConfig"].docs[0]
    config["events"] = ["video.upload.completed"]
    db["webhookConfig"].docs.append({**config, "_id": "second"})
    queue = db["webhookDelivery"]
    write = queue.update_one

    def fail_second(query, update, *, upsert):
        if queue.docs:
            raise RuntimeError("write failed")
        write(query, update, upsert=upsert)

    def upload():
        publisher = build_event_publisher(lambda: db, clock=clock, delivery=build(Mock()))
        publisher.publish_video_upload_completed("视频", "u")

    with monkeypatch.context() as patch:
        patch.setattr(queue, "update_one", fail_second)
        with pytest.raises(RuntimeError, match="write failed"):
            upload()
    first, = queue.docs
    original = first.copy()
    clock.advance(seconds=5)
    upload()
    assert [row["webhookConfigId"] for row in queue.docs] == [HOOK, "second"]
    assert queue.docs[0] == original
