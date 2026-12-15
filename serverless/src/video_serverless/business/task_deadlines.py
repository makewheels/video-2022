"""Bounded recovery for expired raw commands."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.ports.task_deadlines import TaskDeadlineStore

EXPIRABLE = ("SUBMITTED", "PROCESSING")
RETRY_PENDING = "RETRY_PENDING"
DEADLINE_EXPIRED = "Task deadline expired"


def dead_letter_fields(observed, now, error):
    message = error[:500]
    return {"status": "DEAD", "finishTime": now, "errorMessage": message, "deadLetter": {
        "attemptId": observed["attemptId"], "errorMessage": message, "time": now,
    }}


@dataclass(frozen=True)
class TaskDeadlines:
    store: TaskDeadlineStore
    clock: Callable[[], datetime]
    new_attempt_id: Callable[[], str]
    max_attempts: int = 3
    backoff: timedelta = timedelta(minutes=1)

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Positive task attempt budget required")
        if self.backoff < timedelta(milliseconds=1):
            raise ValueError("Positive BSON task backoff required")

    def due(self, now, limit, *, include_retries=False):
        if type(limit) is not int or limit < 1:
            raise ValueError("Positive integer scan limit required")
        statuses = ("CREATED", *EXPIRABLE, RETRY_PENDING) if include_retries else EXPIRABLE
        return self.store.due(now, limit, statuses=statuses)

    def recover(self, limit=100):
        now = self.clock()
        return [changed for row in self.due(now, limit) if (changed := self.expire(row, now)) is not None]

    def expire(self, observed, now):
        if observed["status"] not in EXPIRABLE or observed["deadline"] > now:
            return None
        return self._record_failure(observed, now, DEADLINE_EXPIRED)

    def failed(self, observed, error):
        return self._record_failure(observed, self.clock(), str(error) or type(error).__name__)

    def _record_failure(self, observed, now, error):
        attempts = observed.get("attempts", 0) + 1
        fields = {"attempts": attempts, "errorMessage": error[:500], "deliveryConfirmed": False}
        if attempts >= self.max_attempts:
            fields.update(dead_letter_fields(observed, now, error))
        else:
            fields.update(status=RETRY_PENDING, deadline=now + self.backoff * attempts)
        return self.store.change(observed, fields)

    def requeue(self, task_id, reason):
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A task requeue reason is required")
        row = self.store.get(task_id)
        if row is None or row["status"] != "DEAD":
            return None
        now = self.clock()
        dead_letter = row.get("deadLetter") or {
            "attemptId": row["attemptId"], "errorMessage": row.get("errorMessage"), "time": row.get("finishTime"),
        }
        return self.store.change(row, {
            "status": RETRY_PENDING, "deadline": now, "attempts": 0, "attemptId": self.new_attempt_id(),
            "deliveryCount": 0, "deliveryConfirmed": False, "finishTime": None, "errorMessage": None,
            "deadLetter": None, "requeue": {"reason": reason.strip(), "time": now, "deadLetter": dead_letter},
        })
