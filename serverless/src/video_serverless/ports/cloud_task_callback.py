"""Cloud completion capabilities. All writes in a transaction share one snapshot."""

from collections.abc import Callable, Iterable
from typing import Protocol, TypeVar

from video_serverless.ports.local_output_registration import RegistrationStore
from video_serverless.ports.video_readiness import ReadinessStore


class CompletionRecords(RegistrationStore, ReadinessStore, Protocol):
    def get(self, collection: str, ident: str) -> dict | None: ...
    def patch(self, collection: str, ident: str, fields: dict) -> None: ...
    def serialize_video(self, video_id: str) -> None: ...
    def deleted_task(self, task_id: str) -> bool: ...


T = TypeVar("T")


class CallbackStore(Protocol):
    def atomic(self, operation: Callable[[CompletionRecords], T]) -> T: ...
    def due(self, now, limit: int) -> Iterable[dict]: ...


class MpsJobs(Protocol):
    def query(self, job_id: str) -> dict:
        """Return status RUNNING, SUCCEEDED or FAILED and optional errorMessage."""
        ...
