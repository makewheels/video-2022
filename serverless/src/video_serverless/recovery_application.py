"""Explicit entry points for an independent timer and durable message consumer."""

from dataclasses import dataclass

from video_serverless.business.raw_file_completion import RawFileCompletion
from video_serverless.business.task_recovery import RawTaskQueue


@dataclass(frozen=True)
class RecoveryApplication:
    queue: RawTaskQueue
    worker: RawFileCompletion

    def recover(self, limit=100):
        return self.queue.recover(limit)

    def recover_task(self, observed):
        return self.queue.recover_task(observed)

    def consume(self, task_id, attempt_id, delivery_count):
        return self.queue.consume(task_id, attempt_id, delivery_count, self.worker.process)
