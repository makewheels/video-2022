"""One decision returned by an atomic debit of the shared bucket pair."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class RateLimitDecision:
    minute_limit: int
    day_limit: int
    minute_remaining: int
    day_remaining: int
    reset: int
    retry_after: int


class RateLimitStore(Protocol):
    def consume(self, key: str, application: bool) -> RateLimitDecision: ...
