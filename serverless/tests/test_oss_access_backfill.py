from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from starlette.testclient import TestClient
from test_oss_access_batches import Progress

from video_serverless.adapters.mongo_oss_access_batches import MongoOssAccessBatches
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.oss_access_batches import BatchProgress, BatchStatus

PATH = "/admin/oss-access-logs/backfill"
START, END = "2026-12-08", "2026-12-09"
RANGE = {"startDate": START, "endDate": END}
# UTC is still December 12, so December 10 is inside M060's default lag window.
NOW = datetime(2026, 12, 13, 1, tzinfo=timezone(timedelta(hours=8)))


def build(**options):
    return build_backend_application(Mock(), None, profile="dev", local_clock=lambda: NOW, display_timezone=UTC,
                                     worker=0, datacenter=0, **options)


def page(next_token=None):
    return SimpleNamespace(object_list=[], is_truncated=next_token is not None, next_continuation_token=next_token)


@pytest.fixture
def setup(monkeypatch):
    progress = Progress()
    monkeypatch.setattr("video_serverless.backend_bootstrap.MongoOssAccessBatches", lambda **_: progress)
    bucket = Mock(bucket_name="logs")
    bucket.list_objects_v2.return_value = page()
    options = dict(oss_access_log_bucket=bucket, oss_access_log_prefix="source/access/",
                   oss_access_log_consumer=Mock())
    return SimpleNamespace(bucket=bucket, progress=progress, options=options)


@pytest.fixture
def client(setup):
    with TestClient(create_user_asgi(build(oss_access_backfill=True, **setup.options))) as client:
        yield client


def test_range_returns_after_both_dates_are_done(client, setup):
    response = client.post(PATH, json=RANGE)
    assert response.status_code == 200
    assert response.json() == {"code": 0, "message": "success", "data": {"dates": [
        {"date": START, "status": "done"}, {"date": END, "status": "done"},
    ]}}
    assert setup.bucket.list_objects_v2.call_args_list == [
        call(prefix=f"source/access/2026/12/{day}/", continuation_token="", max_keys=1000) for day in ("08", "09")
    ]
    assert all(setup.progress.latest(day).status == BatchStatus.DONE for day in (START, END))


@pytest.mark.parametrize("changes,message", [
    ({"startDate": "20261208"}, "startDate 必须为有效的 YYYY-MM-DD 日期"),
    ({"endDate": "2026-02-30"}, "endDate 必须为有效的 YYYY-MM-DD 日期"),
    ({"endDate": None}, "endDate 必须为有效的 YYYY-MM-DD 日期"),
    ({"startDate": END, "endDate": START}, "startDate 不能晚于 endDate"),
    ({"startDate": "2026-11-08"}, "日期范围不能超过 31 天"),
    ({"endDate": "2026-12-10"}, "日期范围包含未满滞后窗口的 UTC 日期"),
    ({"force": "true"}, "force 必须为 true 或 false"),
])
def test_invalid_range_never_starts_collection(client, setup, changes, message):
    response = client.post(PATH, json=RANGE | changes)
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": message, "data": None}
    setup.bucket.list_objects_v2.assert_not_called()
    assert not setup.progress.batches


def test_max_days_is_inclusive_and_configurable(setup):
    app = build(oss_access_backfill=True, oss_access_backfill_max_days=1, **setup.options)
    with TestClient(create_user_asgi(app)) as client:
        assert client.post(PATH, params=RANGE).json()["message"] == "日期范围不能超过 1 天"
        result = client.post(PATH, params=RANGE | {"startDate": END}).json()
    assert result["data"]["dates"] == [{"date": END, "status": "done"}]
    assert setup.bucket.list_objects_v2.call_count == 1


def test_repeat_skips_completed_pages_and_force_restarts_from_first_page(client, setup):
    setup.bucket.list_objects_v2.side_effect = lambda *, continuation_token, **_: page(
        None if continuation_token else "second",
    )
    expected = client.post(PATH, params=RANGE).json()
    assert expected["code"] == 0
    first_calls = list(setup.bucket.list_objects_v2.call_args_list)
    first_batches = dict(setup.progress.batches)
    assert len(first_calls) == 4
    assert client.post(PATH, json=RANGE | {"force": False}).json() == expected
    assert setup.bucket.list_objects_v2.call_args_list == first_calls
    assert setup.progress.batches == first_batches

    assert client.post(PATH, json=RANGE | {"force": True}).json() == expected
    assert setup.bucket.list_objects_v2.call_args_list == first_calls * 2
    for day in (START, END):
        batches = setup.progress.batches
        assert batches[(day, 1)] == first_batches[(day, 1)]
        assert batches[(day, 2)].force_reason == "HTTP backfill force=true"
        assert batches[(day, 2)].input_token is None
        assert batches[(day, 2)].batch_id != batches[(day, 0)].batch_id
        assert batches[(day, 3)].input_token == "second"
        assert batches[(day, 3)].status == BatchStatus.DONE


@pytest.mark.parametrize("checkpoint_conflict", [False, True])
def test_first_day_failure_still_processes_second_day(client, setup, monkeypatch, checkpoint_conflict):
    if checkpoint_conflict:
        save = setup.progress.save
        monkeypatch.setattr(setup.progress, "save", lambda batch: batch.date != START and save(batch))
    else:
        setup.bucket.list_objects_v2.side_effect = [OSError("cannot list"), page()]

    response = client.post(PATH, json=RANGE)
    assert response.status_code == 200
    assert response.json() == {"code": 1, "message": "补采失败", "data": {"dates": [
        {"date": START, "status": "failed"}, {"date": END, "status": "done"},
    ]}}
    assert setup.progress.latest(END).status == BatchStatus.DONE


def test_force_reason_round_trips_and_old_documents_remain_readable():
    database = Mock()
    store = MongoOssAccessBatches(database_provider=lambda: database, bucket_name="logs", log_prefix="source/access")
    collection = database.get_collection.return_value
    batch = BatchProgress(date=START, batch_id="batch-0", batch_number=0, input_token=None, update_time=NOW)
    assert store.save(batch)
    collection.find_one.return_value = collection.insert_one.call_args.args[0]
    assert store.latest(START) == batch
    forced = replace(batch, batch_id="batch-1", batch_number=1, force_reason="HTTP backfill force=true")
    assert store.save(forced)
    document = collection.insert_one.call_args.args[0]
    assert document["forceReason"] == forced.force_reason
    collection.find_one.return_value = document
    assert store.latest(START) == forced


@pytest.mark.parametrize("enable_batches", [False, True])
def test_route_default_is_disabled_even_with_daily_collector(setup, enable_batches):
    app = build(oss_access_batches=enable_batches, **setup.options)
    with TestClient(create_user_asgi(app)) as client:
        assert client.post(PATH, json=RANGE).status_code == 404
    setup.bucket.list_objects_v2.assert_not_called()
