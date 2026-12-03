from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from bson import BSON, ObjectId
from bson.int64 import Int64
from test_backend_viewing_routing import build
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.mongo_startup_journal import MongoStartupJournal


def snapshot(journal):
    journal.save(
        created_at=datetime(2024, 1, 2, 11, 4, 5, 678900, tzinfo=timezone(timedelta(hours=8))),
        host_info={"name": "fixture-host"}, jvm_info={"version": "fixture-version"}, os_info={"name": "fixture-os"},
        runtime_info={"freeMemory": Int64(2**40)}, user_info={"name": "fixture-user"},
    )


def assert_snapshot(document):
    assert document == {
        "createTime": datetime(2024, 1, 2, 3, 4, 5, 678000),
        "hostInfo": {"name": "fixture-host"}, "jvmInfo": {"version": "fixture-version"},
        "osInfo": {"name": "fixture-os"}, "runtimeInfo": {"freeMemory": Int64(2**40)},
        "userInfo": {"name": "fixture-user"},
    }
    assert isinstance(document["runtimeInfo"]["freeMemory"], Int64)


def test_startup_snapshot_is_explicit_and_retains_bson_shape():
    provider = Mock()
    build(provider)
    journal = MongoStartupJournal(provider)
    provider.assert_not_called()
    snapshot(journal)
    provider.assert_called_once_with()
    database = provider.return_value
    database.get_collection.assert_called_once_with("startupLog")
    insert = database.get_collection.return_value.insert_one
    insert.assert_called_once()
    document, = insert.call_args.args
    assert_snapshot(BSON.encode(document).decode())


def test_startup_snapshot_uses_legacy_collection_with_generated_id(isolated_database):
    snapshot(MongoStartupJournal(lambda: isolated_database))
    row = isolated_database.startupLog.find_one()
    assert isinstance(row.pop("_id"), ObjectId)
    assert_snapshot(row)
