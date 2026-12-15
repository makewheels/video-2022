"""Drain persisted raw task work in response to a single wakeup."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from video_serverless.business.task_deadlines import RETRY_PENDING
from video_serverless.business.task_recovery import MissingRawCommand
from video_serverless.ports.task_events import EventQueue, InboxStore, TaskStore

_DELIVERY = ("attemptId", "deliveryCount")
_LEASE = (*_DELIVERY, "status", "deadline")


@dataclass(frozen=True)
class TaskEvents:
    queue: EventQueue
    tasks: TaskStore
    inbox: InboxStore
    clock: Callable[[], datetime]
    audit: Callable[[str, str], None]
    task_deadlines: bool = False

    def handle_event(self, event):
        counts = {"processed": 0, "recovered": 0, "skipped": 0}
        if event is None or event == {}:
            return counts
        if not isinstance(event, dict):
            raise ValueError("Expected a task event object")
        action = event.get("action", "task-accepted")
        if action not in ("task-accepted", "timer", "recover"):
            raise ValueError("Unsupported task event")
        batch_size = event.get("limit", 100)
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("Positive task event batch size required")
        targeted = "taskId" in event or "taskIds" in event
        task_ids = self._task_ids(event)
        identity = {field: event[field] for field in _DELIVERY if field in event}
        if "attemptId" in identity and (not isinstance(identity["attemptId"], str) or not identity["attemptId"]):
            raise ValueError("Expected a nonempty attempt ID")
        if "deliveryCount" in identity and type(identity["deliveryCount"]) is not int:
            raise ValueError("Expected an integer delivery count")
        errors = []

        def run(task_id, expected, recover=False, expire_processing=False):
            try:
                processed, recovered, reason = self._run(
                    task_id, expected, recover=recover, expire_processing=expire_processing)
                counts["processed"] += processed
                counts["recovered"] += recovered
                if reason:
                    self.audit(task_id, reason)
                    counts["skipped"] += 1
            except Exception as error:
                errors.append(error)

        if targeted or action == "task-accepted":
            for task_id in task_ids:
                run(task_id, identity, recover=action in ("timer", "recover"))
        else:
            for row in self.inbox.due(self.clock(), batch_size):
                run(row["_id"], {field: row[field] for field in _LEASE}, recover=True, expire_processing=True)
            for row in self.inbox.pending(self.clock(), batch_size):
                run(row["_id"], {field: row[field] for field in _LEASE}, recover=True)
        if errors:
            raise ExceptionGroup("Task event processing failed", errors)
        return counts

    @staticmethod
    def _task_ids(event):
        ids = event.get("taskIds", ())
        if not isinstance(ids, (list, tuple)):
            raise ValueError("Expected a list of task IDs")
        if "taskId" in event:
            ids = (*ids, event["taskId"])
        if any(not isinstance(task_id, str) or not task_id for task_id in ids):
            raise ValueError("Expected nonempty task IDs")
        return dict.fromkeys(ids)

    def _run(self, task_id, expected, *, recover, expire_processing):
        row = self.tasks.get(task_id)
        if row is None:
            return 0, 0, "missing-task"
        if any(row.get(field) != expected[field] for field in _DELIVERY if field in expected):
            return 0, 0, "stale-delivery"
        if "status" in expected and any(row[field] != expected[field] for field in ("status", "deadline")):
            return 0, 0, "changed-lease"
        status = row["status"]
        due = row["deadline"] <= self.clock()
        recoverable = (status in {"CREATED", "SUBMITTED"} or (expire_processing and status == "PROCESSING")
                       or (self.task_deadlines and status in {"PROCESSING", RETRY_PENDING}))
        if recover and due and recoverable:
            if not self.queue.recover_task(row):
                return 0, 0, "lost-recovery-claim"
            # The unscoped recovery pass reads its fresh deliveries in the pending pass.
            if expire_processing:
                return 0, 1, None
            current = self.tasks.get(task_id)
            if current is None:
                return 0, 1, "missing-task"
            if current["status"] in {"DEAD", RETRY_PENDING}:
                return 0, 1, None
            # Only follow the successor of this dispatch, never a different attempt or generation.
            if (current["attemptId"] != row["attemptId"] or
                    current["deliveryCount"] != row["deliveryCount"] + 1):
                return 0, 1, "stale-delivery"
            processed, reason = self._consume(current)
            return processed, 1, reason
        processed, reason = self._consume(row)
        return processed, 0, reason

    def _consume(self, row):
        if row["status"] == "PROCESSING":
            return 0, "already-claimed"
        if row["status"] != "SUBMITTED" or not row["deliveryConfirmed"] or row["deadline"] <= self.clock():
            return 0, "not-consumable"
        try:
            if self.queue.consume(task_id=row["_id"], attempt_id=row["attemptId"],
                                  delivery_count=row["deliveryCount"], observed_deadline=row["deadline"]):
                return 1, None
        except MissingRawCommand:
            return 0, "missing-task"
        return 0, "lost-consume-claim"
