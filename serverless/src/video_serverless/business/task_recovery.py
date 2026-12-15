"""Durable raw-command submission, consumption and deadline handling."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.business.task_deadlines import RETRY_PENDING, TaskDeadlines
from video_serverless.ports.task_inbox import TaskDelivery, TaskInbox


class MissingRawCommand(LookupError):
    pass


@dataclass(frozen=True)
class RawTaskQueue:
    inbox: TaskInbox
    delivery: TaskDelivery
    clock: Callable[[], datetime]
    lease: timedelta = timedelta(minutes=5)
    max_deliveries: int = 3
    deadlines: TaskDeadlines | None = None

    def __post_init__(self):
        if self.lease < timedelta(milliseconds=1) or self.max_deliveries < 1:
            raise ValueError("A positive BSON lease and delivery budget are required")

    def submit(self, video_id: str) -> None:
        task_id = "raw-completion-" + video_id
        now = self.clock()
        document = {
            "_id": task_id, "attemptId": task_id, "attemptCount": 1, "status": "CREATED",
            "deadline": now, "createTime": now, "payloadSnapshot": {"videoId": video_id},
            "deliveryCount": 0, "deliveryConfirmed": False,
        }
        if self.deadlines is not None:
            document["attempts"] = 0
        row = self.inbox.create(document)
        if row and row["status"] == "CREATED":
            if self.dispatch(row):
                return
            row = self.inbox.get(task_id)
        if row and (row["status"] in {"PROCESSING", "SUCCEEDED"} or
                    (row["status"] == "SUBMITTED" and row["deliveryConfirmed"])):
            return
        if self.deadlines is not None and row and row["status"] == RETRY_PENDING:
            return
        raise RuntimeError("Raw command delivery is unconfirmed or dead")

    def dispatch(self, row):
        claimed = self.inbox.change(row, {
            "status": "SUBMITTED", "deadline": self.clock() + self.lease,
            "deliveryCount": row["deliveryCount"] + 1, "deliveryConfirmed": False,
        })
        if claimed is None:
            return False
        try:
            self.delivery.send(claimed["_id"], claimed["attemptId"], claimed["deliveryCount"])
        except Exception as error:
            if self.deadlines is not None:
                self.deadlines.failed(claimed, error)
            raise
        self.inbox.change(claimed, {"deliveryConfirmed": True})
        return True

    def consume(self, task_id, attempt_id, delivery_count, process, *, observed_deadline=None):
        row = self.inbox.get(task_id)
        if row is None:
            raise MissingRawCommand("Missing raw command")
        now = self.clock()
        if (row["status"] != "SUBMITTED" or row["attemptId"] != attempt_id or
                row["deliveryCount"] != delivery_count or row["deadline"] <= now or
                (observed_deadline is not None and row["deadline"] != observed_deadline)):
            return
        claimed = self.inbox.change(row, {"status": "PROCESSING", "deadline": now + self.lease})
        if claimed:
            try:
                process(claimed["payloadSnapshot"]["videoId"])
            except Exception as error:
                if self.deadlines is not None:
                    self.deadlines.failed(claimed, error)
                raise
            return self.inbox.change(claimed, {"status": "SUCCEEDED", "finishTime": self.clock()}) is not None

    def recover_task(self, row):
        if self.deadlines is not None:
            now = self.clock()
            # CREATED marks an unsent command; its deadline is the first eligible dispatch time.
            if row["status"] in {"CREATED", RETRY_PENDING}:
                return row["deadline"] <= now and self.dispatch(row)
            return self.deadlines.expire(row, now) is not None
        if row["status"] == "PROCESSING" or row["deliveryCount"] >= self.max_deliveries:
            reason = "Execution outcome unknown" if row["status"] == "PROCESSING" else "Delivery budget exhausted"
            return self.inbox.change(row, {
                "status": "DEAD", "finishTime": self.clock(), "errorMessage": reason}) is not None
        return self.dispatch(row)

    def recover(self, limit=100):
        if limit < 1:
            raise ValueError("Scan limit must be positive")
        changed = 0
        failures = []
        now = self.clock()
        due = (self.inbox.due(now, limit) if self.deadlines is None
               else self.deadlines.due(now, limit, include_retries=True))
        for row in due:
            try:
                changed += self.recover_task(row)
            except Exception as error:
                failures.append(error)
        if failures:
            raise ExceptionGroup("Raw command recovery failed", failures)
        return changed
