import json
import os
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from pymongo import MongoClient
from pymongo.errors import AutoReconnect, DuplicateKeyError, OperationFailure
from test_backend_runtime import config as config
from test_fc_watch_notify import database as database
from test_scf_watch_notify import QUERY, invoke
from test_scf_watch_notify import entry as entry

from video_serverless import backend_runtime

FLAG = "ENABLE_SCF_WATCH_TRANSACTION"


def code():
    return json.loads(invoke()["body"])["code"]


def test_unknown_commit(entry, database):
    env, post = entry
    env[FLAG] = "true"
    session = database.client.start_session.return_value.__enter__.return_value

    def uncertain(body, **options):
        body(session)
        raise OperationFailure("uncertain", details={"errorLabels": ["UnknownTransactionCommitResult"]})

    session.with_transaction.side_effect = uncertain
    assert code() == 1
    assert database.watchLog.insert_one.call_args.kwargs["session"] is session
    assert database.video.find_one_and_update.call_args.kwargs["session"] is session
    assert database.video.find_one_and_update.call_count == 1
    post.assert_not_called()


@pytest.fixture(scope="module")
def replica():
    if os.getenv("RUN_LOCAL_WATCH_RS") != "1":
        pytest.skip("Requires host mongod and loopback")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    root = Path(tempfile.gettempdir()).resolve()
    name = "watch" + uuid4().hex
    with tempfile.TemporaryDirectory(dir=root, prefix=name) as folder:
        assert Path(folder).resolve().parent == root and Path(folder).name.startswith(name)
        host = f"127.0.0.1:{port}"
        with subprocess.Popen(["mongod", "--dbpath", folder, "--bind_ip", "127.0.0.1", "--port", str(port),
                               "--nounixsocket", "--replSet", name, "--logpath", folder + "/mongo.log"]) as proc:
            try:
                with MongoClient(host, directConnection=True, serverSelectionTimeoutMS=8000) as client:
                    assert client.admin.command("serverStatus")["pid"] == proc.pid
                    client.admin.command("replSetInitiate", {"_id": name, "members": [{"_id": 0, "host": host}]})
                    for _ in range(150):
                        if client.admin.command("hello")["isWritablePrimary"]:
                            break
                        time.sleep(.1)
                    else:
                        pytest.fail("No primary")
                    # The bootstrap connection predates logical session support.
                    with MongoClient(host, replicaSet=name, serverSelectionTimeoutMS=8000) as active:
                        assert active.admin.command("serverStatus")["pid"] == proc.pid
                        yield active[name]
            finally:
                proc.terminate()
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()


@pytest.mark.parametrize("fault", ["before", "lost-response", "missing", "race"])
def test_atomic_retry(replica, entry, database, monkeypatch, fault):
    env, post = entry
    env[FLAG] = "true"
    db = replica
    db.watchLog.delete_many({})
    db.video.delete_many({})
    db.video.insert_one({"_id": QUERY["videoId"], "status": "READY", "title": "fixture-title",
                         "watch": {"watchCount": 0}})
    database.client = db.client
    database.watchLog = db.watchLog
    database.video.find_one.side_effect = db.video.find_one

    def state():
        return db.watchLog.count_documents(QUERY), db.video.find_one()["watch"]["watchCount"]

    observed = []

    def send(*args, **kwargs):
        observed.append(state())
        return {"tenant_access_token": "temporary-fixture"}

    post.side_effect = send

    def fail(*args, **kwargs):
        if fault == "missing":
            return None
        if fault == "lost-response":
            db.video.find_one_and_update(*args, **kwargs)
        raise AutoReconnect("injected")

    update = database.video.find_one_and_update
    if fault != "race":
        update.side_effect = fail
        assert code() == 1
        assert state() == (0, 0)
        post.assert_not_called()
        monkeypatch.setattr(backend_runtime, "_runtime", None)
    update.side_effect = db.video.find_one_and_update
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: code(), range(4))) == [0] * 4
    assert code() == 0
    assert state() == (1, 1)
    assert observed == [(1, 1)] * 2


@pytest.mark.parametrize("fault", ["before", "lost-response", "missing"])
def test_abort_then_cold_retry(entry, database, monkeypatch, fault):
    env, post = entry
    env[FLAG] = "true"
    session = database.client.start_session.return_value.__enter__.return_value
    committed = []
    pending = []

    def transaction(body, **options):
        pending.clear()
        result = body(session)
        post.assert_not_called()
        committed.extend(pending)
        return result

    def insert(document, **options):
        assert options["session"] is session
        pending.append(document)

    def update(*args, **options):
        assert options["session"] is session
        if fault == "missing":
            return None
        if fault == "lost-response":
            pending.append(1)
        raise AutoReconnect("injected")

    session.with_transaction.side_effect = transaction
    database.watchLog.insert_one.side_effect = insert
    database.watchLog.find_one.side_effect = lambda *a, **kw: committed[0] if committed else None
    database.video.find_one_and_update.side_effect = update
    assert code() == 1
    assert not committed
    post.assert_not_called()
    monkeypatch.setattr(backend_runtime, "_runtime", None)
    database.video.find_one_and_update.side_effect = None
    assert code() == code() == 0
    assert len(committed) == 1
    assert database.video.find_one_and_update.call_count == 2
    assert post.call_count == 2


@pytest.mark.parametrize("matched", [True, False])
def test_claim_conflict_requires_same_event(entry, database, matched):
    env, post = entry
    env[FLAG] = "true"
    session = database.client.start_session.return_value.__enter__.return_value
    session.with_transaction.side_effect = lambda body, **options: body(session)
    database.watchLog.insert_one.side_effect = DuplicateKeyError("conflict")
    database.watchLog.find_one.side_effect = [None, QUERY if matched else None]
    assert code() == (0 if matched else 1)
    identity = database.watchLog.insert_one.call_args.args[0]["_id"]
    assert database.watchLog.find_one.call_args.args[0] == QUERY | {"_id": identity}
    database.video.find_one_and_update.assert_not_called()
    post.assert_not_called()
