"""Collect one day of OSS data with durable page and object checkpoints."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from enum import StrEnum

from video_serverless.ports.oss_access_batches import (
    BatchProgress,
    BatchStatus,
    Lister,
    LogParser,
    ProgressStore,
    RowConsumer,
)


class DayResult(StrEnum):
    SKIPPED = "skipped"
    DONE = "done"
    FAILED = "failed"


class ConcurrentBatchUpdate(RuntimeError):
    """Another collector moved the checkpoint. A later invocation can read it again."""


class OssAccessBatches:
    def __init__(
        self, *, lister: Lister, parser: LogParser, progress: ProgressStore, consume: RowConsumer,
        log_prefix: str, clock: Callable[[], datetime], new_batch_id: Callable[[], str],
        lag_days: int = 2, page_size: int = 1000, max_attempts: int = 3,
        day_prefix: Callable[[date], str] | None = None,
    ):
        self.log_prefix = log_prefix.rstrip("/")
        if not self.log_prefix or lag_days < 0 or not 1 <= page_size <= 1000 or max_attempts < 1:
            raise ValueError("A log prefix, nonnegative lag, page size 1–1000 and positive attempt limit are required")
        self.lister = lister
        self.parser = parser
        self.progress = progress
        self.consume = consume
        self.clock = clock
        self.new_batch_id = new_batch_id
        self.lag_days = lag_days
        self.page_size = page_size
        self.max_attempts = max_attempts
        self.day_prefix = day_prefix

    def _now(self) -> datetime:
        now = self.clock()
        if now.utcoffset() is None:
            raise ValueError("The clock must return a timezone-aware datetime")
        return now.astimezone(UTC)

    def is_eligible(self, day: date) -> bool:
        return (self._now().date() - day).days > self.lag_days

    def run_day(self, day: date, *, force_reason: str | None = None) -> DayResult:
        if isinstance(day, datetime):
            raise TypeError("run_day expects a UTC date")
        if not self.is_eligible(day):
            return DayResult.SKIPPED
        return self._collect_day(day=day, force_reason=force_reason)

    def run_scheduled_day(self, *, day: date) -> DayResult:
        """Run the date already selected by the legacy schedule's timezone and lag rules."""
        return self._collect_day(day=day, force_reason=None)

    def _collect_day(self, *, day: date, force_reason: str | None) -> DayResult:
        day_key = day.isoformat()
        prefix = self.day_prefix(day) if self.day_prefix else f"{self.log_prefix}/{day_key.replace('-', '/')}/"
        batch = self.progress.latest(day_key)
        # A forced run starts a series of new checkpoints after the last completed page.
        restart = bool(force_reason and batch and batch.status == BatchStatus.DONE and batch.next_token is None)
        if batch is not None and batch.status != BatchStatus.DONE:
            if batch.attempts >= self.max_attempts:
                if batch.status == BatchStatus.PENDING:
                    self._update(
                        batch, status=BatchStatus.FAILED,
                        last_error=batch.last_error or "Interrupted during the final attempt",
                    )
                return DayResult.FAILED
            batch = self._update(batch, status=BatchStatus.PENDING, attempts=batch.attempts + 1)
            batch = self._process(batch, prefix)

        while batch is None or batch.status == BatchStatus.DONE:
            if batch is not None and batch.next_token is None and not restart:
                return DayResult.DONE
            batch = BatchProgress(
                date=day_key, batch_id=self.new_batch_id(), batch_number=0 if batch is None else batch.batch_number + 1,
                input_token=None if batch is None else batch.next_token, update_time=self._now(),
                force_reason=force_reason if restart else None,
            )
            restart = False
            self._save(batch)
            batch = self._process(batch, prefix)
        return DayResult.FAILED

    def _save(self, batch: BatchProgress) -> BatchProgress:
        if not self.progress.save(batch):
            raise ConcurrentBatchUpdate(f"Progress changed for {batch.date}, page {batch.batch_number}")
        return batch

    def _update(self, batch: BatchProgress, **changes) -> BatchProgress:
        return self._save(replace(batch, revision=batch.revision + 1, update_time=self._now(), **changes))

    def _process(self, batch: BatchProgress, prefix: str) -> BatchProgress:
        try:
            if batch.keys is None:
                page = self.lister.list_page(prefix=prefix, token=batch.input_token, page_size=self.page_size)
                if page.next_token is not None and page.next_token == batch.input_token:
                    raise ValueError("OSS continuation token did not advance")
                batch = self._update(batch, keys=page.keys, objects_seen=len(page.keys), next_token=page.next_token)

            keys = batch.keys
            for index in range(batch.objects_parsed, len(keys)):
                key = keys[index]
                with self.parser.open(key, batch.batch_id, key) as rows:
                    for ordinal, row in enumerate(rows):
                        self.consume(batch.batch_id, key, ordinal, row)
                if index + 1 == len(keys):
                    return self._update(
                        batch, objects_parsed=index + 1, status=BatchStatus.DONE, keys=None, last_error=None,
                    )
                batch = self._update(batch, objects_parsed=index + 1)
            return self._update(batch, status=BatchStatus.DONE, keys=None, last_error=None)
        except ConcurrentBatchUpdate:
            raise
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"[:2048]
            return self._update(batch, status=BatchStatus.FAILED, last_error=detail)
