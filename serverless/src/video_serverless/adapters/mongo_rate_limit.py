"""Mongo owns the clock and atomically refills and debits both buckets in one document."""

from datetime import UTC, timedelta

from pymongo import ReturnDocument

from video_serverless.ports.rate_limit import RateLimitDecision

# A token is represented by period_ms units. Each millisecond earns capacity units.
_PERIODS = {"minute": 60_000, "day": 86_400_000}


def _debit_pipeline(minute, day, now):
    initial = {"minute": minute, "day": day}
    # Clamp against the previous timestamp in case the database wall clock moves backwards.
    initialize = {"checkedMs": {"$toLong": now},
                  "at": {"$max": [now, {"$ifNull": ["$at", now]}]},
                  "previous": {"$ifNull": ["$at", now]}}
    refill, debit = {}, {}
    delays = []
    for name, period in _PERIODS.items():
        limit = "$" + name + "Limit"
        balance = "$" + name
        initialize[name + "Limit"] = {"$ifNull": [limit, initial[name]]}
        capacity = {"$multiply": [limit, period]}
        elapsed = {"$subtract": ["$at", "$previous"]}
        earned = {"$multiply": [{"$min": [period, elapsed]}, limit]}
        refill[name] = {"$min": [capacity, {"$add": [{"$ifNull": [balance, capacity]}, earned]}]}
        ok = {"$gte": [balance, period]}
        debit[name + "Ok"] = ok
        debit[name] = {"$cond": [ok, {"$subtract": [balance, period]}, balance]}
        delays.append({"$cond": [{"$gt": [limit, 0]},
                                 {"$ceil": {"$divide": [{"$subtract": [capacity, balance]}, limit]}}, 0]})
    return [{"$set": initialize}, {"$set": refill}, {"$set": debit},
            {"$set": {"expiresAt": {"$add": ["$at", {"$max": delays}]}}}, {"$unset": "previous"}]


class MongoRateLimitStore:
    def __init__(self, database_provider, *, clock=None):
        self._clock = clock
        self._database_provider = database_provider

    def ensure_ttl_index(self):
        self._database_provider()["rateLimitBucket"].create_index("expiresAt", expireAfterSeconds=0)

    @staticmethod
    def _limits(db, key, application):
        if application:
            config = db["rateLimitConfig"].find_one({"appId": key}) or {}
            return config.get("minuteLimit", 60), config.get("dayLimit", 10000)
        return 30, 5000

    def status(self, key, application, now):
        db = self._database_provider()
        minute, day = self._limits(db, key, application)
        doc = db["rateLimitBucket"].find_one({"_id": key})
        remaining = [minute, day]
        if doc:
            # Project the refill without persisting or debiting it. Mongo stores UTC milliseconds.
            at = doc["at"]
            if at.tzinfo is None:
                at = at.replace(tzinfo=UTC)
            elapsed = max(0, (now - at) // timedelta(milliseconds=1))
            remaining = []
            for name, period in _PERIODS.items():
                capacity = doc[name + "Limit"]
                remaining.append(min(capacity, (doc[name] + elapsed * capacity) // period))
        return RateLimitDecision(minute, day, *remaining, int(now.timestamp()) + 60, 0)

    def consume(self, key, application):
        db = self._database_provider()
        minute, day = self._limits(db, key, application)
        now = self._clock() if self._clock else "$$NOW"
        doc = db["rateLimitBucket"].find_one_and_update(
            {"_id": key}, _debit_pipeline(minute, day, now),
            upsert=True, return_document=ReturnDocument.AFTER,
        )
        retry = 0
        for name, period in _PERIODS.items():
            if not doc[name + "Ok"]:
                limit = doc[name + "Limit"]
                # Java casts positive infinity to Long.MAX_VALUE for a zero-capacity bucket.
                divisor = limit * 1000
                retry = max(1, (period - doc[name] + divisor - 1) // divisor) if divisor else 2**63 - 1
                break
        reset = doc["checkedMs"] // 1000 + 60
        return RateLimitDecision(minute, day, doc["minute"] // _PERIODS["minute"],
                                 doc["day"] // _PERIODS["day"], reset, retry)
