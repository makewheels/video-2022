from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from bson import BSON
from pymongo.errors import DuplicateKeyError

from video_serverless.adapters.mongo_oss_access_batches import MongoOssAccessBatches
from video_serverless.adapters.oss_access_logs import OssAccessLogs
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.oss_access_batches import DayResult, OssAccessBatches
from video_serverless.ports.oss_access_batches import BatchProgress, BatchStatus, LogPage

NOW = datetime(2026, 12, 12, 23, 30, tzinfo=UTC)
DAY = date(2026, 12, 9)
PREFIX = "source/access/2026/12/09/"


class Lister:
    def __init__(self, pages, events):
        self.pages = pages
        self.events = events

    def list_page(self, *, prefix, token, page_size):
        self.events.append(("list", prefix, token, page_size))
        page = self.pages[token]
        if isinstance(page, Exception):
            raise page
        return page


class Parser:
    def __init__(self, events):
        self.events = events
        self.failures = {}

    @contextmanager
    def open(self, key, batch_id, file_id):
        assert key == file_id
        self.events.append(("parse", key))
        if key in self.failures:
            raise self.failures[key]
        yield iter([{"key": key}, {"key": key}])


class Progress:
    def __init__(self):
        self.batches = {}

    def latest(self, date):
        return max((batch for batch in self.batches.values() if batch.date == date),
                   key=lambda batch: batch.batch_number, default=None)

    def save(self, batch):
        key = (batch.date, batch.batch_number)
        previous = self.batches.get(key)
        expected_revision = 0 if previous is None else previous.revision + 1
        if batch.revision != expected_revision:
            return False
        self.batches[key] = batch
        return True


@pytest.fixture
def dependencies():
    events = []
    parser = Parser(events)
    lister = Lister({
        None: LogPage(("a", "b"), "second"),
        "second": LogPage(("c", "d"), "third"),
        "third": LogPage(("e",), None),
    }, events)
    progress = Progress()
    ids = count()
    rows = {}

    def consume(batch_id, key, ordinal, row):
        events.append(("consume", key, ordinal))
        rows.setdefault((batch_id, key, ordinal), row)

    def collector(**options):
        defaults = dict(lister=lister, parser=parser, progress=progress, consume=consume, log_prefix="source/access/",
                        clock=lambda: NOW, new_batch_id=lambda: f"batch-{next(ids)}", page_size=2)
        return OssAccessBatches(**{**defaults, **options})

    return SimpleNamespace(collector=collector, events=events, lister=lister, parser=parser, progress=progress,
                           rows=rows, consume=consume)


def test_three_pages_are_processed_in_token_order(dependencies):
    d = dependencies
    assert d.collector().run_day(DAY) == DayResult.DONE
    assert [event for event in d.events if event[0] != "consume"] == [
        ("list", PREFIX, None, 2), ("parse", "a"), ("parse", "b"),
        ("list", PREFIX, "second", 2), ("parse", "c"), ("parse", "d"),
        ("list", PREFIX, "third", 2), ("parse", "e"),
    ]
    batches = list(d.progress.batches.values())
    assert [(batch.input_token, batch.next_token) for batch in batches] == [
        (None, "second"), ("second", "third"), ("third", None),
    ]
    assert [batch.objects_parsed for batch in batches] == [2, 2, 1]
    assert all(batch.objects_seen == batch.objects_parsed and batch.status == BatchStatus.DONE
               and batch.keys is None and batch.attempts == 1 for batch in batches)


def test_default_lag_excludes_today_and_previous_two_days(dependencies):
    d = dependencies
    collector = d.collector()
    for offset in range(3):
        assert collector.run_day(NOW.date() - timedelta(days=offset)) == DayResult.SKIPPED
    assert d.events == []
    assert d.progress.batches == {}
    assert collector.run_day(DAY) == DayResult.DONE


@pytest.mark.parametrize("local_time", [
    NOW.astimezone(timezone(timedelta(hours=8))),
    datetime(2026, 12, 12, 23, 30, tzinfo=timezone(-timedelta(hours=8))),
])
def test_date_boundary_and_prefix_use_utc(dependencies, local_time):
    d = dependencies
    utc_day = local_time.astimezone(UTC).date()
    assert local_time.date() != utc_day
    collector = d.collector(clock=lambda: local_time)
    assert collector.run_day(utc_day - timedelta(days=2)) == DayResult.SKIPPED
    day = utc_day - timedelta(days=3)
    assert collector.run_day(day) == DayResult.DONE
    assert d.events[0] == ("list", f"source/access/{day:%Y/%m/%d}/", None, 2)
    assert d.progress.latest(day.isoformat()).update_time.tzinfo is UTC


def test_resume_second_page_after_interruption_skips_completed_objects(dependencies):
    d = dependencies
    d.parser.failures["d"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        d.collector().run_day(DAY)
    interrupted = d.progress.latest(DAY.isoformat())
    assert interrupted.status == BatchStatus.PENDING
    assert (interrupted.input_token, interrupted.next_token) == ("second", "third")
    assert (interrupted.objects_seen, interrupted.objects_parsed) == (2, 1)

    del d.parser.failures["d"]
    start = len(d.events)
    assert d.collector().run_day(DAY) == DayResult.DONE
    assert [event for event in d.events[start:] if event[0] != "consume"] == [
        ("parse", "d"), ("list", PREFIX, "third", 2), ("parse", "e"),
    ]
    resumed = d.progress.batches[(DAY.isoformat(), 1)]
    assert (resumed.batch_id, resumed.attempts, resumed.status) == (interrupted.batch_id, 2, BatchStatus.DONE)


def test_complete_day_rerun_has_no_parse_output_or_progress_writes(dependencies):
    d = dependencies
    assert d.collector().run_day(DAY) == DayResult.DONE
    before = (list(d.events), dict(d.rows), dict(d.progress.batches))
    assert d.collector().run_day(DAY) == DayResult.DONE
    assert (d.events, d.rows, d.progress.batches) == before
    assert len(d.rows) == 10
    assert len(d.progress.batches) == 3


def test_failed_batch_retries_then_stops_and_keeps_error(dependencies):
    d = dependencies
    d.parser.failures["d"] = OSError("read failed")
    for attempt in (1, 2, 3):
        assert d.collector().run_day(DAY) == DayResult.FAILED
        failed = d.progress.latest(DAY.isoformat())
        assert (failed.status, failed.attempts, failed.last_error) == (
            BatchStatus.FAILED, attempt, "OSError: read failed",
        )
        assert failed.objects_parsed == 1
    events = list(d.events)
    assert d.collector().run_day(DAY) == DayResult.FAILED
    assert d.progress.latest(DAY.isoformat()) == failed
    assert d.events == events
    assert [event[1] for event in events if event[0] == "parse"] == ["a", "b", "c", "d", "d", "d"]
    assert len(d.progress.batches) == 2


def test_listing_failure_retries_same_input_token(dependencies):
    d = dependencies
    d.lister.pages["second"] = OSError("cannot list yet")
    assert d.collector().run_day(DAY) == DayResult.FAILED
    assert d.progress.latest(DAY.isoformat()).input_token == "second"
    d.lister.pages["second"] = LogPage((), "third")
    assert d.collector().run_day(DAY) == DayResult.DONE
    assert [event[2] for event in d.events if event[0] == "list"] == [None, "second", "second", "third"]


def test_partial_row_delivery_replays_with_stable_identity(dependencies):
    d = dependencies

    def interrupt(batch_id, key, ordinal, row):
        d.consume(batch_id, key, ordinal, row)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        d.collector(consume=interrupt).run_day(DAY)
    assert len(d.rows) == 1
    assert d.collector().run_day(DAY) == DayResult.DONE
    assert len(d.rows) == 10
    assert ("batch-0", "a", 0) in d.rows


def test_oss_adapter_uses_one_sdk_page_and_requires_token_for_truncation():
    calls = []
    result = SimpleNamespace(object_list=[SimpleNamespace(key="a")], is_truncated=True, next_continuation_token="next")

    def list_objects_v2(**options):
        calls.append(options)
        return result

    lister = OssAccessLogs(bucket=SimpleNamespace(list_objects_v2=list_objects_v2))
    assert lister.list_page(prefix=PREFIX, token=None, page_size=5) == LogPage(("a",), "next")
    assert calls == [dict(prefix=PREFIX, continuation_token="", max_keys=5)]
    result.next_continuation_token = ""
    with pytest.raises(ValueError, match="missing its continuation token"):
        lister.list_page(prefix=PREFIX, token="next", page_size=5)


def test_mongo_progress_round_trip_and_stale_write_protection():
    database = Mock()
    collection = database.get_collection.return_value
    store = MongoOssAccessBatches(database_provider=lambda: database, bucket_name="logs", log_prefix="source/access/")
    database.get_collection.assert_not_called()
    batch = BatchProgress(date=DAY.isoformat(), batch_id="batch-0", batch_number=0, input_token=None, update_time=NOW)
    assert store.save(batch)
    name = database.get_collection.call_args.args[0]
    codec = database.get_collection.call_args.kwargs["codec_options"]
    assert name == "ossAccessLogBatch"
    assert collection.create_index.call_args.kwargs["unique"]

    pending = replace(batch, revision=1, keys=("a", "b"), objects_seen=2, next_token="second")
    collection.replace_one.return_value.matched_count = 1
    assert store.save(pending)
    condition, document = collection.replace_one.call_args.args
    assert condition == {"_id": document["_id"], "revision": 0}
    assert (document["batchId"], document["objectsSeen"], document["nextToken"], document["status"]) == (
        "batch-0", 2, "second", "pending",
    )
    collection.find_one.return_value = BSON.encode(document).decode(codec_options=codec)
    assert store.latest(DAY.isoformat()) == pending
    collection.find_one.assert_called_once_with(
        {"source": {"bucket": "logs", "prefix": "source/access"}, "date": DAY.isoformat()},
        sort=[("batchNumber", -1)],
    )

    collection.replace_one.return_value.matched_count = 0
    assert not store.save(pending)
    collection.insert_one.side_effect = DuplicateKeyError("page already exists")
    assert not store.save(batch)


def test_backend_explicit_opt_in_assembles_without_oss_or_mongo_io():
    def database():
        pytest.fail("assembly must not open Mongo")

    options = dict(profile="dev", local_clock=lambda: NOW, display_timezone=UTC, worker=0, datacenter=0)
    assert build_backend_application(database, None, **options).oss_access_batches is None
    with pytest.raises(ValueError, match="explicit log bucket"):
        build_backend_application(database, None, oss_access_batches=True, **options)
    app = build_backend_application(
        database, None, oss_access_batches=True, oss_access_log_bucket=SimpleNamespace(bucket_name="logs"),
        oss_access_log_prefix="source/access", oss_access_log_consumer=lambda *args: None, **options,
    )
    assert app.oss_access_batches.run_day(NOW.date()) == DayResult.SKIPPED
