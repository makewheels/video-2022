"""Run in a dedicated interpreter with PYTHONPATH=src."""
import json
import os
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymongo

NAME = "video_2022_migration_test"
MARKER = {"_id": "video-2022", "purpose": "isolated-migration-test"}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


@contextmanager
def standalone(path):
    require(path.resolve(strict=True) == path and (path / "WiredTiger").is_file(), "Expected existing dbpath")
    require(not any(item.is_symlink() for item in path.rglob("*")), "Unexpected symlink")
    with _launch(path) as instance:
        yield instance


@contextmanager
def _launch(path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    uri = f"mongodb://127.0.0.1:{port}/?directConnection=true"
    process = subprocess.Popen([
        "mongod", "--dbpath", str(path), "--bind_ip", "127.0.0.1", "--port", str(port),
        "--nounixsocket", "--setParameter", "ttlMonitorEnabled=false",
        "--setParameter", "diagnosticDataCollectionEnabled=false",
    ], env={"PATH": os.environ["PATH"]}, stdout=subprocess.DEVNULL)
    try:
        with pymongo.MongoClient(uri, serverSelectionTimeoutMS=8000, socketTimeoutMS=3000,
                                 connectTimeoutMS=1000, retryReads=False) as client:
            status = client.admin.command("serverStatus")
            require(process.poll() is None and status["pid"] == process.pid, "Unexpected mongod PID")
            config = client.admin.command("getCmdLineOpts")["parsed"]
            require(config["storage"]["dbPath"] == str(path) and config["net"]["port"] == port
                    and config["net"]["bindIp"] == "127.0.0.1", "Unexpected mongod configuration")
            yield client, uri
            require(process.poll() is None, "mongod exited during acceptance")
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait()


def preview(db, uri):
    require(db.name == NAME, "Wrong database")
    require(db.migration_meta.find_one(MARKER) is not None, "Missing migration marker")
    for suffix in ("public", "private"):
        fixture = {"_id": f"fixture-{suffix}", "visibility": suffix.upper()}
        require(db.video.find_one(fixture, {"_id": 1}) is not None, "Missing fixture")

    reads = []

    def collection(name, **options):
        require(name in {"video", "cover", "user"}, "Unexpected collection")
        target = db.get_collection(name, **options)

        def track(operation):
            method = getattr(target, operation)
            def query(*args, **kwargs):
                reads.append((name, operation))
                return method(*args, **kwargs)
            return query

        return SimpleNamespace(find=track("find"), find_one=track("find_one"),
                               count_documents=track("count_documents"))

    class LocalClient:
        def __init__(self, address, **options):
            require(address == uri, "Unexpected URI")

        def __getitem__(self, name):
            require(name == NAME, "Unexpected database")
            return SimpleNamespace(get_collection=collection)

    env = dict(BACKEND_READ_ONLY_PREVIEW="true", V2_PREVIEW_MONGODB_URI=uri,
               V2_PREVIEW_MONGODB_DATABASE=NAME, V2_PREVIEW_COVER_BASE_URL="https://covers.invalid")
    with patch.dict(os.environ, env, clear=True), patch.object(pymongo, "MongoClient", LocalClient):
        from index import main_handler
        from video_serverless import backend_runtime

        with patch.object(backend_runtime, "_runtime", None):
            event = {"httpMethod": "GET", "headers": {"Host": "serverless.oneclick.video"},
                     "path": "/video/getPublicVideoList", "queryString": {"skip": "0", "limit": "10"}}
            reply = main_handler(event, None)
            require(reply["statusCode"] == 200 and ("video", "find") in reads, "Preview query failed")
            body = json.loads(reply["body"])
            data = body["data"]
            require(body["code"] == 0 and data["total"] == 1 and
                    [(v["id"], v["visibility"]) for v in data["list"]] == [("fixture-public", "PUBLIC")],
                    "Unexpected preview results")
            reads.clear()
            denied = main_handler(event | {"httpMethod": "POST"}, None)
            require(denied["statusCode"] == 403 and not reads, "Write guard failed")


if __name__ == "__main__":
    with standalone(Path.home() / ".local/share/video-2022/migration-test") as (client, uri):
        preview(client[NAME], uri)
    print("PASS fixture-public only, POST 403, mongod stopped")
