import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, call
from zoneinfo import ZoneInfo

import pytest
import test_oss_access_backfill
from test_oss_access_backfill import PATH, page
from test_oss_access_batches import Progress
from test_oss_inventory import ROW, Bucket

from video_serverless import backend_fc
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.oss_access_batches import BatchStatus

ZONE = ZoneInfo("Asia/Shanghai")
LOG_ACTION = "oss-access-daily"
INVENTORY_ACTION = "oss-inventory-daily"
LOG_TIME = "2026-12-12T16:00:00Z"
INVENTORY_TIME = "2026-12-12T18:00:00Z"
MANIFEST = "source/inventory/2026-12-12/run/manifest.json"
setup = test_oss_access_backfill.setup


def build(**options):
    return build_backend_application(
        options.pop("database", Mock()), None, profile="dev", worker=0, datacenter=0,
        local_clock=options.pop("clock", lambda: datetime.fromisoformat(LOG_TIME)),
        display_timezone=ZONE, **options,
    )


def timer(action, time):
    return {"triggerName": "daily", "triggerTime": time, "payload": json.dumps({"action": action})}


def install(monkeypatch, app):
    runtime = SimpleNamespace(application=app, recover=Mock(), base_url="https://example.invalid")
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: runtime)
    return runtime


@pytest.mark.parametrize("action,time", [(LOG_ACTION, LOG_TIME), (INVENTORY_ACTION, INVENTORY_TIME)])
def test_daily_actions_are_disabled_by_default_and_do_not_run_global_recovery(monkeypatch, setup, action, time):
    app = build(oss_access_backfill=True, **setup.options)
    runtime = install(monkeypatch, app)
    with pytest.raises(ValueError, match="disabled"):
        backend_fc.handler(timer(action, time), None)
    runtime.recover.assert_not_called()
    setup.bucket.list_objects_v2.assert_not_called()


def test_log_timer_uses_scheduled_local_date_and_shares_backfill_checkpoint(monkeypatch, setup):
    clock = Mock(return_value=datetime.fromisoformat(LOG_TIME))
    app = build(clock=clock, oss_access_daily=True, oss_access_backfill=True, **setup.options)
    runtime = install(monkeypatch, app)
    request = {
        "httpMethod": "POST", "path": PATH,
        "body": json.dumps({"startDate": "2026-12-11", "endDate": "2026-12-11"}),
    }
    assert "未满滞后窗口" in json.loads(backend_fc.handler(request, None)["body"])["message"]
    setup.bucket.list_objects_v2.assert_not_called()

    event = timer(LOG_ACTION, LOG_TIME)
    assert backend_fc.handler(event, None) == {"date": "2026-12-11", "status": "done"}
    clock.return_value += timedelta(days=3)
    assert backend_fc.handler(event, None) == {"date": "2026-12-11", "status": "done"}
    assert json.loads(backend_fc.handler(request, None)["body"])["data"]["dates"] == [
        {"date": "2026-12-11", "status": "done"},
    ]
    setup.bucket.list_objects_v2.assert_called_once_with(
        prefix="source/access/2026/12/11/", continuation_token="", max_keys=1000,
    )
    runtime.recover.assert_not_called()


def test_log_failure_is_retryable_and_does_not_enable_http_backfill(monkeypatch, setup):
    app = build(oss_access_daily=True, **setup.options)
    install(monkeypatch, app)
    setup.bucket.list_objects_v2.side_effect = [page("next"), OSError("unavailable"), page()]
    event = {"action": LOG_ACTION, "triggerTime": LOG_TIME}
    with pytest.raises(RuntimeError, match="2026-12-11"):
        backend_fc.handler(event, None)
    assert setup.progress.latest("2026-12-11").status == BatchStatus.FAILED
    assert backend_fc.handler(event, None) == {"date": "2026-12-11", "status": "done"}
    assert [entry.kwargs["continuation_token"] for entry in setup.bucket.list_objects_v2.call_args_list] == [
        "", "next", "next",
    ]
    assert backend_fc.handler({"httpMethod": "POST", "path": PATH, "action": LOG_ACTION}, None)["statusCode"] == 404
    assert setup.bucket.list_objects_v2.call_count == 3


@pytest.mark.parametrize("value", [None, "2026-12-13T00:00:00", "invalid"])
def test_invalid_scheduled_time_does_not_start_collection(monkeypatch, setup, value):
    install(monkeypatch, build(oss_access_daily=True, **setup.options))
    with pytest.raises(ValueError, match="triggerTime"):
        backend_fc.handler(timer(LOG_ACTION, value), None)
    setup.bucket.list_objects_v2.assert_not_called()
    assert not setup.progress.batches


@pytest.mark.parametrize("manifest_available_on_retry", [True, False])
def test_inventory_manifest_and_partial_rows_recover_after_parent_write(monkeypatch, manifest_available_on_retry):
    progress = Progress()
    stores = {}

    def build_progress(**options):
        stores.update(options)
        return progress

    monkeypatch.setattr("video_serverless.backend_bootstrap.MongoOssAccessBatches", build_progress)
    bucket = Bucket([("one.csv", ROW + b"second,bucket,,Archive\n")])
    get_object = bucket.get_object
    manifest_requests = []

    def read_object(key):
        if key != MANIFEST:
            return get_object(key)
        manifest_requests.append(key)
        if len(manifest_requests) > 1 and not manifest_available_on_retry:
            raise FileNotFoundError(key)
        return get_object("manifest.json")

    bucket.get_object = read_object
    bucket.list_objects_v2 = Mock(side_effect=[page("next"), SimpleNamespace(
        object_list=[SimpleNamespace(key=MANIFEST)], is_truncated=False,
    )])
    database = Mock()
    collections = {"ossInventory": Mock(), "ossInventoryItem": Mock()}
    database.get_collection.side_effect = collections.__getitem__
    parents, items = {}, {}

    def save_parent(query, update, *, upsert):
        assert upsert
        parents.setdefault(query["_id"], update["$setOnInsert"])

    def save_item(query, update, *, upsert):
        assert upsert
        document = update["$setOnInsert"]
        if not items and document["objectName"] == "a/b+c,d":
            items[query["_id"]] = document
            raise KeyboardInterrupt
        items.setdefault(query["_id"], document)

    collections["ossInventory"].update_one.side_effect = save_parent
    collections["ossInventory"].find_one.side_effect = lambda query: parents.get(query["_id"])
    collections["ossInventoryItem"].update_one.side_effect = save_item
    options = dict(database=lambda: database, oss_inventory_daily=True, oss_inventory_bucket=bucket,
                   oss_inventory_prefix="source/inventory/")
    runtime = install(monkeypatch, build(**options))
    event = timer(INVENTORY_ACTION, INVENTORY_TIME)
    with pytest.raises(KeyboardInterrupt):
        backend_fc.handler(event, None)
    checkpoint = progress.latest("2026-12-13")
    assert checkpoint.status == BatchStatus.PENDING and checkpoint.keys == (MANIFEST,)
    assert len(parents) == len(items) == 1
    install(monkeypatch, build(**options))
    result = {"date": "2026-12-13", "status": "done"}
    assert backend_fc.handler(event, None) == result
    assert backend_fc.handler(event, None) == result
    assert stores["collection_name"] == "ossInventoryBatch"
    assert bucket.list_objects_v2.call_args_list == [
        call(prefix="source/inventory/2026-12-12", continuation_token=token, max_keys=1000)
        for token in ("", "next")
    ]
    assert len(parents) == 1
    assert manifest_requests == [MANIFEST]
    collections["ossInventory"].update_one.assert_called_once()
    assert {row["objectName"] for row in items.values()} == {"a/b+c,d", "second"}
    assert all(row["inventoryId"] in parents for row in items.values())
    assert progress.latest("2026-12-13").batch_id == checkpoint.batch_id
    assert progress.latest("2026-12-13").status == BatchStatus.DONE
    assert [key for key, _ in bucket.opened] == ["manifest.json", "one.csv", "one.csv"]
    assert all(stream.closed for _, stream in bucket.opened)
    runtime.recover.assert_not_called()


def test_inventory_retries_discovery_if_manifest_was_missing(monkeypatch):
    progress = Progress()
    monkeypatch.setattr("video_serverless.backend_bootstrap.MongoOssAccessBatches", lambda **_: progress)
    bucket = Bucket([])
    get_object = bucket.get_object
    bucket.get_object = lambda key: get_object("manifest.json" if key == MANIFEST else key)
    bucket.list_objects_v2 = Mock(side_effect=[
        page("next"), page(), SimpleNamespace(object_list=[SimpleNamespace(key=MANIFEST)], is_truncated=False),
    ])
    database = Mock()
    database.get_collection.return_value.find_one.return_value = None
    install(monkeypatch, build(database=lambda: database, oss_inventory_daily=True, oss_inventory_bucket=bucket,
                               oss_inventory_prefix="source/inventory"))
    event = timer(INVENTORY_ACTION, INVENTORY_TIME)
    with pytest.raises(RuntimeError, match="2026-12-13"):
        backend_fc.handler(event, None)
    assert progress.latest("2026-12-13").status == BatchStatus.FAILED
    assert not bucket.opened
    database.get_collection.assert_not_called()
    assert backend_fc.handler(event, None) == {"date": "2026-12-13", "status": "done"}
    assert [entry.kwargs["continuation_token"] for entry in bucket.list_objects_v2.call_args_list] == ["", "next", ""]
    assert progress.latest("2026-12-13").attempts == 2
    assert database.get_collection.call_args_list == [call("ossInventory")]
