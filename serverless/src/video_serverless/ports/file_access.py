"""Storage capabilities for signed delivery, independent of providers and HTTP."""

from dataclasses import dataclass, field
from typing import Protocol

from video_serverless.ports.playback_signatures import AccessClaim
from video_serverless.ports.request_identity import RequestMetadata


class FileAccessEvents(Protocol):
    """M013 owns durable access logging and fees after verification, before key lookup."""

    def record(self, claim: AccessClaim, request: RequestMetadata) -> None: ...


class FileRedirectKeys(Protocol):
    def key_for_file(self, file_id: str | None) -> str | None: ...


class FileRedirectUrls(Protocol):
    def sign(self, key: str, validity_seconds: int) -> str: ...


@dataclass(frozen=True)
class FileRedirectResult:
    url: str | None = field(default=None, repr=False)
    error_code: int | None = None
    detail: str | None = None
