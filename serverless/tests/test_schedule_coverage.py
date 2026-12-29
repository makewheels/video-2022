"""Offline parity checks for the legacy Spring schedules and private FC events."""

import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_oss_daily_collection import build, install, timer

from video_serverless import backend_fc
from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore

ROOT = Path(__file__).resolve().parents[2]
JAVA = ROOT / "archive/java/video/src/main/java/com/github/makewheels/video2022"
AUDIT = ROOT / "docs/requirements/2026-10-14-serverless-backend/overview/audit.md"

# Keep the historical inventory separate from what is still scheduled in Java.
BILL = "finance/bill/CreateBillTask.createAccessFeeBill"
RECOVERY = "transcode/task/FcTimeoutRecoveryService.recover"
BUCKETS = "openapi/ratelimit/RateLimitService.cleanupIdleBuckets"
STORAGE = "video/ChangeStorageClassTask.run"
MPS = "transcode/mps/MpsFallbackService"
COLLECTIONS = {
    "oss/osslog/GenerateOssAccessLogTask.generateOssAccessLog": ("oss-access-daily", "2026-12-12T16:00:00Z"),
    "oss/inventory/GenerateInventoryTask.generateInventory": ("oss-inventory-daily", "2026-12-12T18:00:00Z"),
}


def test_current_schedules_and_retired_sources_match_audit():
    section = AUDIT.read_text(encoding="utf-8").split("## 3. 全部定时入口")[1].split("\n## ")[0]
    assert set(re.findall(r"^\| `([^`]+)`", section, re.M)) == {BILL, RECOVERY, BUCKETS, STORAGE, MPS, *COLLECTIONS}
    assert "@EnableScheduling" in (JAVA / "VideoApplication.java").read_text(encoding="utf-8")
    schedules = []
    for path in JAVA.rglob("*.java"):
        source = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="utf-8"), flags=re.S)
        matches = re.findall(r"@Scheduled\s*\(([^)]*)\)\s*public\s+void\s+(\w+)\s*\(", source)
        assert len(matches) == source.count("@Scheduled"), path
        for cadence, method in matches:
            entry = path.relative_to(JAVA).with_suffix("").as_posix() + "." + method
            key, value = cadence.split("=", 1)
            schedules.append((entry, key.strip(), value.strip().replace("_", "")))
    assert sorted(schedules) == sorted([
        (BILL, "cron", '"0 0 0 * * ?"'),
        (RECOVERY, "fixedDelay", "60000"),
        (BUCKETS, "fixedRate", "300000"),
    ])
    for entry in (MPS, *COLLECTIONS):
        assert not (JAVA / (entry.split(".")[0] + ".java")).exists()
    assert (JAVA / "video/ChangeStorageClassTask.java").is_file()


@pytest.mark.parametrize("entry", [STORAGE, MPS, BUCKETS, BILL])
def test_unmapped_java_names_cannot_fall_through_to_recovery(monkeypatch, entry):
    # Storage was commented out, fallback retired, and shared buckets use expiry.
    # Daily bill aggregation alone does not implement the Java transaction step.
    runtime = install(monkeypatch, build())
    scheduled = "2026-12-12T16:00:00Z"
    for event in ({"action": entry, "triggerTime": scheduled}, timer(entry, scheduled)):
        with pytest.raises(ValueError, match="Unsupported backend event"):
            backend_fc.handler(event, None)
    runtime.recover.assert_not_called()


def test_shared_buckets_use_expiry_in_place_of_jvm_cleanup():
    buckets = Mock()
    store = MongoRateLimitStore(database_provider=lambda: {"rateLimitBucket": buckets})
    buckets.create_index.assert_not_called()
    store.ensure_ttl_index()
    buckets.create_index.assert_called_once_with("expiresAt", expireAfterSeconds=0)


def test_recovery_keeps_explicit_limit_with_trigger_time(monkeypatch):
    runtime = install(monkeypatch, build())
    backend_fc.handler({"action": "recover", "triggerTime": "2026-12-12T16:00:00Z", "limit": 3}, None)
    runtime.recover.assert_called_once_with(3)


@pytest.mark.parametrize("entry", COLLECTIONS)
def test_legacy_collection_maps_only_to_its_private_handler(monkeypatch, entry):
    action, scheduled = COLLECTIONS[entry]
    logs, inventory = Mock(), Mock()
    app = replace(build(), oss_access_daily=logs, oss_inventory_daily=inventory)
    runtime = install(monkeypatch, app)
    selected, other = (logs, inventory) if "osslog/" in entry else (inventory, logs)
    event = timer(action, scheduled)
    event["payload"] = {"action": action, "triggerTime": "ignored"}
    assert backend_fc.handler(event, None) is selected.run.return_value
    selected.run.assert_called_once_with(trigger_time=scheduled)
    other.run.assert_not_called()
    runtime.recover.assert_not_called()
