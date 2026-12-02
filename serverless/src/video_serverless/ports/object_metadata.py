"""Read-only OSS HEAD contract. last_modified is Unix time in milliseconds."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ObjectMetadata:
    size: int
    etag: str
    content_type: str
    last_modified: int


class ObjectMetadataReads(Protocol):
    def head(self, key: str) -> ObjectMetadata | None: ...
