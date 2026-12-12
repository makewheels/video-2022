"""Persist paid submission acceptance and reconcile ambiguous outcomes."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from video_serverless.business.task_deadlines import dead_letter_fields
from video_serverless.ports.paid_task_guard import PaidTaskLookup, PaidTaskStore


class PaidState(StrEnum):
    NOT_SENT = "NOT_SENT"
    SENDING = "SENDING"
    ACCEPTED = "ACCEPTED"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"


class DispatchResult(StrEnum):
    IN_PROGRESS = "IN_PROGRESS"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class PaidTaskGuard:
    store: PaidTaskStore
    clock: Callable[[], datetime]
    lookup: PaidTaskLookup | None = None
    check_interval: timedelta = timedelta(seconds=30)
    max_checks: int = 2

    def __post_init__(self):
        if self.check_interval < timedelta(milliseconds=1):
            raise ValueError("Positive paid task check interval required")
        if type(self.max_checks) is not int or self.max_checks < 1:
            raise ValueError("Positive paid task check budget required")

    @staticmethod
    def fields(row, state):
        return {"paidState": state.value, "paidRevision": row.get("paidRevision", 0) + 1}

    def pending(self, row):
        return self.fields(row, PaidState.NOT_SENT) | {"paidChecks": 0}

    def claim(self, row, fields):
        state = row.get("paidState") if row else None
        if state in (PaidState.SENDING, PaidState.UNKNOWN):
            return DispatchResult.IN_PROGRESS
        if state != PaidState.NOT_SENT or row.get("status") != "CREATED":
            return DispatchResult.INVALID_STATE
        return self.store.change(row, fields | self.fields(row, PaidState.SENDING) | {
            "paidExecutionDeadline": fields["deadline"], "fcRequestId": None,
        }) or DispatchResult.IN_PROGRESS

    def accepted(self, row, request_id):
        observed = row
        while (observed and observed["attemptId"] == row["attemptId"] and observed["status"] == "SUBMITTED"
               and observed.get("paidState") in (PaidState.SENDING, PaidState.UNKNOWN)):
            deadline = observed["deadline"]
            if observed["paidState"] == PaidState.UNKNOWN:
                deadline = max(deadline, row["paidExecutionDeadline"], self.clock() + self.check_interval)
            fields = self.fields(observed, PaidState.ACCEPTED) | {
                "fcRequestId": request_id, "deadline": deadline,
            }
            if self.store.change(observed, fields) is not None:
                return
            current = self.store.get(row["_id"])
            if not current or current.get("paidRevision") == observed.get("paidRevision"):
                return
            observed = current

    def unknown(self, row):
        self.store.change(row, self.fields(row, PaidState.UNKNOWN) | {
            "deadline": self.clock() + self.check_interval, "paidChecks": row.get("paidChecks", 0),
        })

    def reconcile(self, row):
        """Handle a due SUBMITTED row, returning False for a known acceptance."""
        if not row or row.get("status") != "SUBMITTED" or not row.get("deadline"):
            return DispatchResult.INVALID_STATE
        now = self.clock()
        if row["deadline"] > now:
            return True
        state = row.get("paidState")
        if state == PaidState.ACCEPTED:
            return False
        if state == PaidState.UNKNOWN:
            self._check(row, now)
        elif state == PaidState.SENDING or "paidState" not in row:
            # A legacy request ID could have been left by a previous attempt.
            self.unknown(row)
        else:
            return DispatchResult.INVALID_STATE
        return True

    def _check(self, row, now):
        lease = self.store.change(row, self.fields(row, PaidState.UNKNOWN) | {
            "deadline": now + self.check_interval,
        })
        if lease is None or self.lookup is None:
            return
        try:
            found = self.lookup(lease["provider"], lease["_id"], lease["attemptId"])
        except (OSError, EOFError):
            return
        if found is None:
            return
        if found is not True and found is not False:
            raise ValueError("Invalid paid task lookup result")
        checked = lease.get("paidChecks", 0) + 1
        now = self.clock()
        fields = self.fields(lease, PaidState.UNKNOWN) | {
            "paidChecks": checked, "deadline": max(lease["deadline"], now + self.check_interval),
        }
        if found:
            fields |= self.fields(lease, PaidState.ACCEPTED) | {
                "deadline": max(fields["deadline"], lease.get("paidExecutionDeadline") or now),
            }
        elif checked >= self.max_checks:
            fields |= self.fields(lease, PaidState.FAILED) | dead_letter_fields(
                lease, now, "Paid submission not found after reconciliation"
            ) | {"failureRecorded": False, "deadline": now}
        self.store.change(lease, fields)
