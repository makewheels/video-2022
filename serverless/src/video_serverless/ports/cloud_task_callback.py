"""Cloud completion capabilities. All writes in a transaction share one snapshot."""

from collections.abc import Callable, Iterable
from typing import Protocol, TypeVar

from video_serverless.ports.cloud_covers import CoverObjects, FcCoverRecords
from video_serverless.ports.local_output_registration import RegistrationObjects, RegistrationStore
from video_serverless.ports.video_readiness import ReadinessStore


class CompletionRecords(FcCoverRecords, RegistrationStore, ReadinessStore, Protocol):
    def get(self, collection: str, ident: str) -> dict | None: ...
    def patch(self, collection: str, ident: str, fields: dict) -> None: ...
    def serialize_video(self, video_id: str) -> bool: ...


class CloudRegistrationObjects(RegistrationObjects, CoverObjects, Protocol):
    pass


T = TypeVar("T")


class CallbackStore(Protocol):
    def atomic(self, operation: Callable[[CompletionRecords], T]) -> T: ...
    def due(self, now, limit: int) -> Iterable[dict]: ...


class MpsJobs(Protocol):
    def query(self, job_id: str) -> dict:
        """Return status RUNNING, SUCCEEDED or FAILED and optional errorMessage."""
        ...
