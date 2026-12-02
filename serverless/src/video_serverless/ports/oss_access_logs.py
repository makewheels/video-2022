"""Sized reads from one open access-log object."""


from typing import Protocol


class LogStream(Protocol):
    def read(self, size: int) -> bytes: ...
