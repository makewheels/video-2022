import json
import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import pytest
from pymongo import MongoClient
from test_request_cycle import cycle, metadata, ok

from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore


@pytest.fixture(scope="module")
def mongo():
    executable = shutil.which("mongod")
    if not executable:
        pytest.skip("local mongod required for shared bucket integration")
    with TemporaryDirectory(prefix="rate-limit-") as directory:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen([executable, "--bind_ip", "127.0.0.1", "--port", str(port),
                                    "--dbpath", directory], stdout=subprocess.DEVNULL)
        try:
            with MongoClient("127.0.0.1", port, serverSelectionTimeoutMS=10000) as client:
                client.admin.command("ping")
                yield client
        finally:
            process.terminate()
            process.wait()


CASES = json.loads((Path(__file__).parents[1] / "contracts/ratelimit/cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_http_contract(mongo, case):
    db = mongo[case["name"]]
    now = datetime.fromtimestamp(case["wallEpochSeconds"], timezone.utc)
    store = MongoRateLimitStore(lambda: db, clock=lambda: now)
    request = metadata("/api/v1/videos", None)
    source = case["source"]
    key = request.remote_addr if source == "remoteAddr" else "contract-key"
    headers = {"clientId": (("X-API-Key", "ignored"),), "X-API-Key": (("x-api-key", key),),
               "Bearer": (("Authorization", "Bearer " + key),), "remoteAddr": ()}
    request = replace(request, headers=headers[source])
    config = case["config"] or {}
    if config:
        db.rateLimitConfig.insert_one(dict(config, appId=key))
    if case["tokensBefore"] is not None:
        minute, day = case["tokensBefore"]
        db.rateLimitBucket.insert_one({"_id": key, "minute": minute * 60000, "day": day * 86400000,
                                       "minuteLimit": config.get("minuteLimit", 30 if source == "remoteAddr" else 60),
                                       "dayLimit": config.get("dayLimit", 5000 if source == "remoteAddr" else 10000),
                                       "at": now - timedelta(seconds=case["elapsedSeconds"])})
    result = replace(cycle(), rate_limits=store).run(request, ok, client_id=key if source == "clientId" else None)
    expected = case["expected"]
    assert result.response.status == expected.get("status", 200)
    headers = dict(result.response.headers)
    if expected["chain"]:
        assert result.journal_status == "saved"
        del headers["Content-Type"]
    else:
        assert result.journal_status == "not_started"
        assert json.loads(result.response.body) == expected["body"]
    assert headers == expected["headers"]


def test_two_instances_and_idle_refill(mongo):
    db = mongo.contention
    now = datetime.now(timezone.utc).replace(microsecond=0)
    stores = [MongoRateLimitStore(lambda: db, clock=lambda: now) for _ in range(2)]
    db.rateLimitConfig.insert_one({"appId": "shared", "minuteLimit": 7, "dayLimit": 12})
    stores[0].ensure_ttl_index()
    barrier = Barrier(2)

    def spend(store):
        barrier.wait()
        return [store.consume("shared", True) for _ in range(12)]

    with ThreadPoolExecutor(2) as pool:
        batches = list(pool.map(spend, stores))
    assert sum(r.retry_after == 0 for batch in batches for r in batch) == 7
    doc = db.rateLimitBucket.find_one()
    assert doc["minute"] == doc["day"] == 0
    assert doc["expiresAt"] == (now + timedelta(days=1)).replace(tzinfo=None)
    db.rateLimitConfig.update_one({}, {"$set": {"minuteLimit": 20}})
    now += timedelta(days=1)
    result = stores[1].consume("shared", True)
    assert (result.minute_limit, result.minute_remaining, result.day_remaining) == (20, 6, 11)


def test_database_clock_and_optional_filter(mongo):
    store = MongoRateLimitStore(lambda: mongo.optional)
    ordinary = cycle()
    configured = replace(cycle(), rate_limits=store)
    request = metadata("/api/v1/test", None)
    assert "X-RateLimit-Limit" not in ordinary.run(request, ok).response.headers
    assert "X-RateLimit-Limit" not in configured.run(metadata("/api/v10/test"), ok).response.headers
    response = replace(cycle(), rate_limits=store).run(request, ok).response
    assert response.headers["X-RateLimit-Remaining"] == "29"
    doc = mongo.optional.rateLimitBucket.find_one()
    assert int(response.headers["X-RateLimit-Reset"]) == doc["checkedMs"] // 1000 + 60
