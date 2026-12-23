import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from migration_preview import MARKER, NAME, _launch, preview, standalone


def test_missing_store(tmp_path):
    with pytest.raises(RuntimeError, match="existing dbpath"), standalone(tmp_path.resolve()):
        pytest.fail("empty directory accepted")


@pytest.mark.skipif(os.getenv("RUN_MIGRATION_FIXTURE") != "1", reason="opt-in temporary mongod")
@pytest.mark.skipif(not shutil.which("mongod"), reason="requires local mongod")
def test_isolated_preview(monkeypatch):
    root = Path(tempfile.gettempdir()).resolve()
    path = None
    try:
        path = Path(subprocess.check_output(["mktemp", "-d", str(root / "preview.XXXXXXXX")], text=True).strip())
        with _launch(path) as (client, uri):
            db = client[NAME]
            db.video.insert_many([{"_id": "fixture-" + v.lower(), "visibility": v}
                                  for v in ("PUBLIC", "PRIVATE")])
            with pytest.raises(RuntimeError, match="marker"):
                preview(db, uri)
            db.migration_meta.insert_one(MARKER.copy())
            with pytest.raises(RuntimeError, match="Wrong database"):
                preview(client["wrong"], uri)
        for key in ("MONGODB_URI", "V2_PREVIEW_MONGODB_URI"):
            monkeypatch.setenv(key, "invalid")
        for _ in range(2):
            with standalone(path) as (client, uri):
                preview(client[NAME], uri)
    finally:
        if path and path.resolve() == path and path.parent == root and path.name.startswith("preview."):
            shutil.rmtree(path)


def test_preview_guard_and_handler():
    db = MagicMock()
    db.name = "wrong"
    uri = "mongodb://127.0.0.1:1/?directConnection=true"
    with pytest.raises(RuntimeError, match="Wrong database"):
        preview(db, uri)
    db.name = NAME
    db.migration_meta.find_one.return_value = None
    with pytest.raises(RuntimeError, match="marker"):
        preview(db, uri)
    db.migration_meta.find_one.assert_called_once_with(MARKER)
    db.migration_meta.find_one.return_value = MARKER
    video = db.get_collection.return_value
    video.count_documents.return_value = 1
    cursor = video.find.return_value.sort.return_value.skip.return_value.limit.return_value
    cursor.__iter__.return_value = [{"_id": "fixture-public", "visibility": "PUBLIC"}]
    preview(db, uri)
    assert video.find.call_args_list[0].args == ({"visibility": "PUBLIC"},)
    video.count_documents.return_value = 2
    with pytest.raises(RuntimeError, match="results"):
        preview(db, uri)


@pytest.mark.parametrize("pid,path,reason", [(2, "/fixture", "PID"), (1, "/wrong", "configuration")])
def test_reject_foreign_instance(monkeypatch, pid, path, reason):
    sock = MagicMock()
    sock.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 12345)
    monkeypatch.setattr("migration_preview.socket.socket", sock)
    launch = MagicMock()
    monkeypatch.setattr("migration_preview.subprocess.Popen", launch)
    process = launch.return_value
    process.pid = 1
    process.poll.return_value = None
    connect = MagicMock()
    monkeypatch.setattr("migration_preview.pymongo.MongoClient", connect)
    client = connect.return_value.__enter__.return_value
    client.admin.command.side_effect = [{"pid": pid}, {"parsed": {"storage": {"dbPath": path}}}]
    with pytest.raises(RuntimeError, match=reason), _launch(Path("/fixture")):
        pytest.fail("foreign instance accepted")
    process.terminate.assert_called_once()
    process.wait.assert_called_once()
    client.__getitem__.assert_not_called()
