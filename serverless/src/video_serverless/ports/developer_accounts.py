from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class Developer:
    id: str
    email: str | None
    password_hash: str = field(repr=False)
    name: str | None
    company: str | None
    status: str | None
    created: datetime | None


class DuplicateEmail(ValueError):
    pass


class DeveloperStore(Protocol):
    def by_email(self, email: str | None) -> Developer | None: ...
    def by_id(self, developer_id: str) -> Developer | None: ...
    def insert(self, developer: Developer) -> None: ...


class TokenCodec(Protocol):
    def issue(self, developer: Developer, now: int) -> str: ...
    def identity(self, authorization: str, now: int) -> str | None: ...


class BCrypt(Protocol):
    def gensalt(self, rounds: int, prefix: bytes) -> bytes: ...
    def hashpw(self, password: bytes, salt: bytes) -> bytes: ...
    def checkpw(self, password: bytes, hashed_password: bytes) -> bool: ...
