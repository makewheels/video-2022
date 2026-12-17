from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event, Lock
from unittest.mock import Mock

import pytest

from video_serverless.adapters.mongo_cloud_tasks import MongoCloudTaskInbox
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.cloud_task_submission import CPU, GPU, CloudTaskSubmission
from video_serverless.business.paid_task_guard import DispatchResult, PaidState, PaidTaskGuard
from video_serverless.business.raw_file_completion import RawFileCompletion
from video_serverless.business.task_recovery import RawTaskQueue
from video_serverless.cloud_task_callback_application import CloudTaskCallbackApplication

NOW = datetime(2026, 12, 12, tzinfo=UTC)
KEY = "fc-TRANSCODE-lane"
INTERVAL = timedelta(seconds=7)


class Inbox:
    def __init__(self):
        self.rows = {}
        self.states = []
        self.lock = Lock()

    def create(self, row):
        with self.lock:
            return deepcopy(self.rows.setdefault(row["_id"], row))

    def get(self, task_id):
        with self.lock:
            return deepcopy(self.rows.get(task_id))

    def change(self, observed, fields):
        with self.lock:
            current = self.rows[observed["_id"]]
            lease_fields = ("attemptId", "status", "deadline", "paidRevision")
            if any(current.get(key) != observed.get(key) for key in lease_fields):
                return None
            if "paidState" in fields and fields["paidState"] != current.get("paidState"):
                self.states.append(fields["paidState"])
            current.update(fields)
            return deepcopy(current)

    def due(self, now, limit):
        with self.lock:
            return [deepcopy(row) for row in self.rows.values() if row["deadline"] <= now and (
                row["status"] in {"CREATED", "SUBMITTED", "RETRY_WAIT", "PROCESSING"} or
                (row["status"] == "DEAD" and not row["failureRecorded"])
            )][:limit]


@pytest.fixture
def tasks():
    inbox, clock = Inbox(), Mock(return_value=NOW)
    guard = PaidTaskGuard(inbox, clock, Mock(return_value=True), INTERVAL, 2)
    return CloudTaskSubmission(
        inbox, Mock(), Mock(submit=Mock(return_value=(202, "request"))), Mock(), clock, Mock(),
        "bucket", "endpoint", "https://example.invalid", lambda n: "t" * n, lambda: 0, guard,
    )


def prepare(tasks):
    return tasks.prepare("TRANSCODE", "v", "lane", "source.mp4", "out", playlistKey="out/lane.m3u8")


def expire(tasks):
    tasks.clock.return_value = tasks.inbox.get(KEY)["deadline"]
    tasks.recover()
    return tasks.inbox.get(KEY)


def test_normal_submission_records_state_before_send(tasks):
    def send(provider, payload):
        row = tasks.inbox.get(KEY)
        assert row["paidState"] == PaidState.SENDING
        assert (provider, payload) == (CPU, row["payloadSnapshot"])
        return 202, "request"

    tasks.client.submit.side_effect = send
    row = prepare(tasks)
    assert row["paidState"] == PaidState.NOT_SENT
    assert tasks.dispatch(row) == PaidState.ACCEPTED
    assert tasks.inbox.states == [PaidState.SENDING, PaidState.ACCEPTED]
    assert tasks.inbox.get(KEY)["fcRequestId"] == "request"
    tasks.guard.lookup.assert_not_called()
    tasks.client.submit.assert_called_once()


@pytest.mark.parametrize("outcome", [TimeoutError, ConnectionResetError, EOFError, (503, None), (0, None)])
def test_ambiguous_submission_waits_and_never_resends(tasks, outcome):
    if isinstance(outcome, tuple):
        tasks.client.submit.return_value = outcome
    else:
        tasks.client.submit.side_effect = outcome
    first = prepare(tasks)
    assert tasks.dispatch(first) == PaidState.UNKNOWN
    row = tasks.inbox.get(KEY)
    assert row["paidState"] == PaidState.UNKNOWN
    assert row["deadline"] == NOW + INTERVAL
    assert tasks.dispatch(first) == tasks.dispatch(row) == DispatchResult.IN_PROGRESS
    assert tasks.recover() == 0
    tasks.guard.lookup.assert_not_called()
    tasks.client.submit.assert_called_once()


def test_lookup_hit_reuses_original_attempt(tasks):
    tasks.client.submit.side_effect = TimeoutError
    row = prepare(tasks)
    tasks.dispatch(row)
    accepted = expire(tasks)
    assert accepted["paidState"] == PaidState.ACCEPTED and accepted["status"] == "SUBMITTED"
    assert accepted["paidChecks"] == 1
    assert accepted["deadline"] == accepted["paidExecutionDeadline"]
    tasks.guard.lookup.assert_called_once_with(CPU, KEY, row["attemptId"])
    tasks.client.submit.assert_called_once()


def test_late_submit_confirmation_supersedes_unknown_lease(tasks):
    def send(provider, payload):
        assert provider == GPU and payload["taskId"] == KEY
        assert expire(tasks)["paidState"] == PaidState.UNKNOWN
        return 202, "late-request"

    tasks.client.submit.side_effect = send
    row = tasks.prepare("TRANSCODE", "v", "lane", "source.mp4", "out", GPU, playlistKey="out/lane.m3u8")
    assert tasks.dispatch(row) == PaidState.ACCEPTED
    accepted = tasks.inbox.get(KEY)
    assert accepted["paidState"] == PaidState.ACCEPTED and accepted["fcRequestId"] == "late-request"
    tasks.guard.lookup.assert_not_called()
    tasks.client.submit.assert_called_once()


def test_absence_only_dead_letters_after_configured_budget(tasks):
    tasks.client.submit.side_effect = TimeoutError
    tasks.guard = replace(tasks.guard, max_checks=3)
    tasks.guard.lookup.side_effect = [False, None, TimeoutError, False, False]
    row = prepare(tasks)
    tasks.dispatch(row)
    for checks in (1, 1, 1, 2):
        waiting = expire(tasks)
        assert waiting["paidState"] == PaidState.UNKNOWN
        assert waiting["paidChecks"] == checks
        assert waiting["deadline"] == tasks.clock() + INTERVAL
        assert tasks.recover() == 0
    dead = expire(tasks)
    assert dead["status"] == "DEAD" and dead["paidState"] == PaidState.FAILED
    assert dead["paidChecks"] == 3 and dead["deadLetter"]["attemptId"] == row["attemptId"]
    assert expire(tasks)["failureRecorded"] is True
    tasks.media.failed.assert_called_once()
    tasks.client.submit.assert_called_once()


def test_concurrent_dispatch_reports_in_progress(tasks):
    sending, finish = Event(), Event()

    def send(*args):
        sending.set()
        assert finish.wait(5)
        return 202, "request"

    tasks.client.submit.side_effect = send
    first = prepare(tasks)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(tasks.dispatch, first)
        try:
            assert sending.wait(5)
            assert pool.submit(tasks.dispatch, prepare(tasks)).result(timeout=5) == DispatchResult.IN_PROGRESS
            assert pool.submit(tasks.dispatch, first).result(timeout=5) == DispatchResult.IN_PROGRESS
        finally:
            finish.set()
        assert pending.result(timeout=5) == PaidState.ACCEPTED
    tasks.client.submit.assert_called_once()


@pytest.mark.parametrize("row", [None, {}, {"status": "CREATED"}, {"status": "CREATED", "paidState": None}])
def test_guard_returns_explicit_error_for_missing_state(tasks, row):
    assert tasks.guard.claim(row, {}) == DispatchResult.INVALID_STATE
    assert tasks.dispatch(row) == DispatchResult.INVALID_STATE


def test_concurrent_recovery_uses_one_lookup_per_lease(tasks):
    tasks.client.submit.side_effect = TimeoutError
    tasks.dispatch(prepare(tasks))
    stale = tasks.inbox.get(KEY)
    tasks.clock.return_value = stale["deadline"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(tasks.guard.reconcile, [stale, stale]))
    tasks.guard.lookup.assert_called_once()
    assert tasks.inbox.get(KEY)["paidState"] == PaidState.ACCEPTED
    tasks.client.submit.assert_called_once()


def test_claimed_send_survives_process_exit_before_state_update(tasks):
    tasks.client.submit.side_effect = SystemExit
    with pytest.raises(SystemExit):
        tasks.dispatch(prepare(tasks))
    assert tasks.inbox.get(KEY)["paidState"] == PaidState.SENDING
    assert expire(tasks)["paidState"] == PaidState.UNKNOWN
    tasks.guard.lookup.assert_not_called()
    assert expire(tasks)["paidState"] == PaidState.ACCEPTED
    tasks.client.submit.assert_called_once()


def test_accepted_task_recovers_after_lost_response_and_interrupted_lookup(tasks):
    accepted = set()

    def send(provider, payload):
        accepted.add((provider, payload["taskId"], payload["attemptId"]))
        raise TimeoutError("acceptance response lost")

    def lookup(provider, task_id, attempt_id):
        return (provider, task_id, attempt_id) in accepted

    tasks.client.submit.side_effect = send
    row = prepare(tasks)
    assert tasks.dispatch(row) == PaidState.UNKNOWN
    unknown = tasks.inbox.get(KEY)
    assert unknown["fcRequestId"] is None
    assert accepted == {(CPU, KEY, row["attemptId"])}
    interrupted = Mock(side_effect=SystemExit)
    worker = replace(tasks, guard=replace(tasks.guard, lookup=interrupted))
    tasks.clock.return_value = unknown["deadline"] - timedelta(milliseconds=1)
    assert worker.recover() == 0
    interrupted.assert_not_called()

    tasks.clock.return_value = unknown["deadline"]
    with pytest.raises(SystemExit):
        worker.recover()
    interrupted.assert_called_once_with(CPU, KEY, row["attemptId"])
    leased = tasks.inbox.get(KEY)
    assert leased["paidState"] == PaidState.UNKNOWN and leased["paidChecks"] == 0
    assert leased["deadline"] == unknown["deadline"] + INTERVAL

    restarted_lookup = Mock(side_effect=lookup)
    restarted = replace(tasks, guard=replace(tasks.guard, lookup=restarted_lookup))
    tasks.clock.return_value = leased["deadline"] - timedelta(milliseconds=1)
    assert restarted.recover() == 0
    assert restarted.inbox.get(KEY) == leased
    restarted_lookup.assert_not_called()
    tasks.clock.return_value = leased["deadline"]
    assert restarted.recover() == 1
    restarted_lookup.assert_called_once_with(CPU, KEY, row["attemptId"])

    recovered = tasks.inbox.get(KEY)
    assert (recovered["status"], recovered["paidState"], recovered["paidChecks"]) == (
        "SUBMITTED", PaidState.ACCEPTED, 1,
    )
    assert recovered["attemptId"] == row["attemptId"] and recovered["attemptCount"] == row["attemptCount"]
    assert recovered["deadline"] == unknown["paidExecutionDeadline"]
    assert restarted.recover() == 0
    tasks.client.submit.assert_called_once()
    tasks.media.failed.assert_not_called()


def test_callback_replay_after_confirmation_write_is_interrupted(tasks, monkeypatch):
    change = tasks.inbox.change

    def interrupt_confirmation(row, fields):
        if fields.get("fcRequestId") == "request":
            assert fields["paidState"] == PaidState.ACCEPTED
            tasks.client.submit.assert_called_once_with(CPU, row["payloadSnapshot"])
            raise SystemExit
        return change(row, fields)

    prepared = prepare(tasks)
    with monkeypatch.context() as patch:
        patch.setattr(tasks.inbox, "change", interrupt_confirmation)
        with pytest.raises(SystemExit):
            tasks.dispatch(row=prepared)

    sending = tasks.inbox.get(KEY)
    assert (sending["status"], sending["paidState"], sending["fcRequestId"]) == (
        "SUBMITTED", PaidState.SENDING, None,
    )
    attempt_id = sending["attemptId"]
    key = sending["payloadSnapshot"]["outputDir"] + "/result.json"
    manifest = dict(schemaVersion=1, taskId=KEY, attemptId=attempt_id, operation="TRANSCODE")
    tasks.objects.manifest.return_value = manifest
    restarted = replace(tasks, guard=replace(tasks.guard))
    app = CloudTaskCallbackApplication(callbacks=Mock(), submissions=restarted)
    assert restarted.dispatch(row=sending) == DispatchResult.IN_PROGRESS
    body = dict(taskId=KEY, attemptId=attempt_id, status="SUCCEEDED", outputManifestKey=key)
    assert app.callback(body) == 200
    completed = tasks.inbox.get(KEY)
    assert (completed["status"], completed["paidState"], completed["attemptCount"]) == (
        "SUCCEEDED", PaidState.ACCEPTED, prepared["attemptCount"],
    )
    assert completed["attemptId"] == prepared["attemptId"]
    assert completed["resultManifestKey"] == key and completed["finishTime"] == NOW

    tasks.clock.return_value = completed["deadline"]
    assert app.callback(body) == 200
    assert restarted.recover() == 0
    assert tasks.inbox.get(KEY) == completed
    tasks.objects.manifest.assert_called_once_with(key)
    tasks.media.finish.assert_called_once()
    tasks.media.failed.assert_not_called()
    tasks.guard.lookup.assert_not_called()
    tasks.client.submit.assert_called_once_with(CPU, sending["payloadSnapshot"])


def test_callback_wins_during_final_lookup_and_stale_callback_is_ignored(tasks):
    tasks.guard = replace(tasks.guard, max_checks=1)
    tasks.client.submit.side_effect = TimeoutError
    first = prepare(tasks)
    tasks.dispatch(first)

    def lookup(_, task_id, attempt_id):
        row = tasks.inbox.get(task_id)
        body = {"status": "SUCCEEDED", "attemptId": attempt_id,
                "outputManifestKey": row["payloadSnapshot"]["outputDir"] + "/result.json"}
        assert tasks.callback(row, body | {"attemptId": "old"}) == 200
        assert tasks.inbox.get(task_id)["paidState"] == PaidState.UNKNOWN
        assert tasks.callback(row, body) == 200
        return False

    tasks.guard.lookup.side_effect = lookup
    tasks.objects.manifest.return_value = {
        "schemaVersion": 1, "taskId": KEY, "attemptId": first["attemptId"], "operation": "TRANSCODE",
    }
    done = expire(tasks)
    assert (done["status"], done["paidState"]) == ("SUCCEEDED", PaidState.ACCEPTED)
    assert "deadLetter" not in done
    tasks.media.finish.assert_called_once()
    tasks.client.submit.assert_called_once()


def test_callback_retries_cas_changed_by_send_result(tasks):
    tasks.client.submit.side_effect = TimeoutError
    first = prepare(tasks)
    tasks.dispatch(first)
    stale = tasks.inbox.get(KEY)
    assert expire(tasks)["paidState"] == PaidState.ACCEPTED
    assert tasks.callback(stale, {"status": "FAILED", "attemptId": first["attemptId"], "retryable": False}) == 200
    assert tasks.inbox.get(KEY)["status"] == "DEAD"
    tasks.client.submit.assert_called_once()


def test_legacy_rows_can_be_adopted_without_replaying_unknown_send(tasks):
    old = replace(tasks, guard=None)
    row = prepare(old)
    tasks.client.submit.side_effect = TimeoutError
    old.dispatch(row)
    assert "paidState" not in tasks.inbox.get(KEY)
    assert expire(tasks)["paidState"] == PaidState.UNKNOWN
    assert expire(tasks)["paidState"] == PaidState.ACCEPTED
    tasks.client.submit.assert_called_once()


def test_execution_timeout_retry_leaves_unknown_acceptance_in_reconciliation(tasks):
    tasks.client.submit.side_effect = TimeoutError
    tasks.guard.lookup.return_value = None
    tasks.dispatch(row=prepare(tasks))
    unknown = tasks.inbox.get(KEY)
    restarted = replace(tasks, retry_accepted_timeouts=True)

    waiting = expire(restarted)
    assert (waiting["status"], waiting["paidState"]) == ("SUBMITTED", PaidState.UNKNOWN)
    assert waiting["deadline"] > unknown["deadline"]
    assert waiting["attemptId"] == unknown["attemptId"] and waiting["attemptCount"] == 1
    tasks.guard.lookup.assert_called_once_with(CPU, KEY, unknown["attemptId"])
    tasks.media.failed.assert_not_called()
    tasks.client.submit.assert_called_once()


def test_stale_execution_timeout_scan_preserves_completed_attempt(tasks, monkeypatch):
    tasks.dispatch(row=prepare(tasks))
    observed = tasks.inbox.get(KEY)
    tasks.clock.return_value = observed["deadline"]
    tasks.objects.manifest.return_value = {
        "schemaVersion": 1, "taskId": KEY, "attemptId": observed["attemptId"], "operation": "TRANSCODE",
    }
    assert tasks.callback(row=observed, body={
        "status": "SUCCEEDED", "attemptId": observed["attemptId"],
        "outputManifestKey": observed["payloadSnapshot"]["outputDir"] + "/result.json",
    }) == 200
    completed = tasks.inbox.get(KEY)
    restarted = replace(tasks, retry_accepted_timeouts=True)

    with monkeypatch.context() as scan:
        scan.setattr(tasks.inbox, "due", Mock(return_value=[observed]))
        restarted.recover()
    assert completed["status"] == "SUCCEEDED" and completed["finishTime"] == observed["deadline"]
    assert tasks.inbox.get(KEY) == completed and restarted.recover() == 0
    tasks.media.finish.assert_called_once()
    tasks.media.failed.assert_not_called()
    tasks.client.submit.assert_called_once()


def test_confirmed_throttle_keeps_existing_retry_path(tasks):
    tasks.client.submit.side_effect = [(429, None), (202, "request")]
    row = prepare(tasks)
    assert tasks.dispatch(row) == PaidState.FAILED
    waiting = tasks.inbox.get(KEY)
    assert (waiting["status"], waiting["paidState"]) == ("RETRY_WAIT", PaidState.FAILED)
    assert waiting["deadline"] == NOW + timedelta(minutes=1)
    accepted = expire(tasks)
    assert accepted["paidState"] == PaidState.ACCEPTED and accepted["attemptId"] == row["attemptId"]
    assert tasks.client.submit.call_count == 2
    tasks.guard.lookup.assert_not_called()


def test_opt_in_shares_guard_between_callback_worker_and_timer(tasks):
    database = Mock()
    original = replace(tasks, guard=None)
    legacy = Mock()
    legacy.recover.return_value = 0
    callback = CloudTaskCallbackApplication(legacy, original)
    queue = RawTaskQueue(Inbox(), Mock(), tasks.clock)
    worker = RawFileCompletion(Mock(), Mock(), original, tasks.clock)
    options = dict(profile="test", local_clock=tasks.clock, display_timezone=UTC, worker=0, datacenter=0,
                   cloud_callback=callback, task_events=True, task_event_worker=worker, raw_completion_queue=queue)
    app = build_backend_application(database, object(), **options)
    assert app.cloud_callback.submissions.guard is None
    app = build_backend_application(database, object(), paid_task_guard=True, paid_task_lookup=tasks.guard.lookup,
                                    **options)
    submissions = app.cloud_callback.submissions
    assert app.task_events.queue.worker.tasks is submissions
    assert submissions.guard.check_interval == timedelta(seconds=30) and submissions.guard.max_checks == 2
    tasks.client.submit.side_effect = TimeoutError
    submissions.dispatch(prepare(submissions))
    tasks.clock.return_value = submissions.inbox.get(KEY)["deadline"]
    assert app.cloud_callback.recover() == 1
    assert submissions.inbox.get(KEY)["paidState"] == PaidState.ACCEPTED
    database.assert_not_called()


def test_mongo_guard_cas_matches_observed_revision(monkeypatch, tasks):
    inbox = MongoCloudTaskInbox(Mock())
    collection = Mock()
    monkeypatch.setattr(MongoCloudTaskInbox, "collection", collection)
    monkeypatch.setattr("video_serverless.adapters.mongo_cloud_tasks.with_active_video",
                        lambda _database, _video, change: change("session", None))
    row = prepare(tasks)
    inbox.change(row, {"paidState": "SENDING"})
    match, update = collection.find_one_and_update.call_args.args
    assert match == {"_id": KEY, "attemptId": row["attemptId"], "status": "CREATED", "deadline": NOW,
                     "paidRevision": row["paidRevision"]}
    assert update == {"$set": {"paidState": "SENDING"}}
    assert collection.find_one_and_update.call_args.kwargs["session"] == "session"
