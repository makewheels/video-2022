"""Linux candidate smoke test; a local runtime check, not an FC deployment."""

import argparse
import importlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import warnings
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock, patch

# -I ignores the script directory; add only the committed tool directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_support import read_zip  # noqa: E402


def smoke(directory: Path, flavor: str):
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="video-release-smoke-", dir=root) as name:
        task = Path(name).resolve()
        assert task.parent == root and task.name.startswith("video-release-smoke-")
        for filename, data in read_zip(directory / "payload.zip").items():
            path = task / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        sys.path.insert(0, str(task))
        assert not any(name.startswith("video_serverless") for name in sys.modules)
        os.environ["PROTOTYPE_TOKEN"] = "isolated-build-probe"
        for key in ["MONGODB_URI", "MONGODB_DATABASE"]:
            os.environ.pop(key, None)
        if flavor == "handler":
            handler = importlib.import_module("video_serverless.fc_handler").handler
            assert handler({"rawPath": "/healthCheck"}, None)["statusCode"] == 200
            assert "pymongo" not in sys.modules and "fastapi" not in sys.modules
            reply = handler({"rawPath": "/_prototype/empty",
                             "headers": {"X-Prototype-Token": "isolated-build-probe"}}, None)
            assert json.loads(reply["body"]) == {"ok": True}
        elif flavor == "backend":
            try:
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"oss2\.")
                    backend_smoke()
            except RuntimeError as error:
                sys.exit(str(error))
            assert "fastapi" not in sys.modules
        else:
            web_smoke(task)
        # Import native modules so pure-Python fallbacks cannot hide bad wheels.
        importlib.import_module("bson._cbson")
        if flavor == "web":
            importlib.import_module("pydantic_core._pydantic_core")
    print("Linux ZIP smoke passed: " + flavor)


def preview_smoke(module):
    config = {"V2_PREVIEW_MONGODB_URI": "mongodb://reader:fixture@localhost",
              "V2_PREVIEW_MONGODB_DATABASE": "fixture", "V2_PREVIEW_COVER_BASE_URL": "https://covers.invalid",
              "BACKEND_READ_ONLY_PREVIEW": "true", "BACKEND_HTTP_ONLY": "true"}
    video = MagicMock(spec_set=["find", "count_documents"])
    cursor = video.find.return_value.sort.return_value
    cursor.skip.return_value.limit.return_value.__iter__.return_value = [
        {"_id": "item", "visibility": "PUBLIC", "coverId": "cover", "uploaderId": "user"}]
    video.count_documents.return_value = 1
    cover = MagicMock(spec_set=["find"])
    cover.find.return_value = [{"_id": "cover", "key": "a/b c.jpg"}]
    user = MagicMock(spec_set=["find_one"])
    user.find_one.return_value = None
    db = MagicMock(spec_set=["get_collection"])
    db.get_collection.side_effect = lambda name, **kw: {"video": video, "cover": cover, "user": user}[name]
    runtime = importlib.import_module("video_serverless.backend_runtime")
    with (patch.dict(os.environ, config, clear=True), patch.object(runtime, "_runtime", None),
          patch("pymongo.MongoClient") as client):
        client.return_value.__getitem__.return_value = db

        def get(path):
            event = {"requestContext": {"http": {"method": "GET", "path": path}},
                     "rawQueryString": "skip=0&limit=1"}
            return module.handler(json.dumps(event).encode(), None)

        assert get("/healthCheck")["body"].startswith("ok ")
        assert json.loads(get("/healthz")["body"]) == {"status": "ok"}
        assert get("/heartbeat/add")["statusCode"] == 403
        client.assert_not_called()
        path = "/video/getPublicVideoList"
        reply = get(path)
        assert reply["statusCode"] == 200
        result = json.loads(reply["body"])
        assert result["code"] == 0 and result["data"]["total"] == 1
        row, = result["data"]["list"]
        assert row["id"] == "item" and row["coverUrl"] == "https://covers.invalid/a/b%20c.jpg"
        assert client.call_args.args == (config["V2_PREVIEW_MONGODB_URI"],)
        client.return_value.__getitem__.assert_called_once_with("fixture")
        video.find.assert_called_once_with({"visibility": "PUBLIC"})
        cursor.skip.assert_called_once_with(0)
        cursor.skip.return_value.limit.assert_called_once_with(1)
        video.count_documents.assert_called_once_with({"visibility": "PUBLIC"})
        user.find_one.assert_called_once()
        video.find.side_effect = RuntimeError("offline")
        assert json.loads(get(path)["body"])["code"] == 1


def backend_smoke():
    """Exercise cold start and the public route offline. Replace only Mongo I/O."""
    stage = "imports"
    try:
        import pymongo
        from pymongo.collection import Collection

        client = pymongo.MongoClient
        module = importlib.import_module("video_serverless.backend_fc")
        stage = "read-only preview"
        preview_smoke(module)
        base = "https://example.invalid"
        config = dict.fromkeys(("OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET", "CALLBACK_SECRET",
                                "TRANSCODE_INVOKE_SECRET", "PLAYBACK_SIGNATURE_SECRET"), "fixture")
        config.update(dict.fromkeys(("PUBLIC_BASE_URL", "COVER_ACCESS_BASE_URL", "INTERNAL_BASE_URL",
                                     "TRANSCODE_CPU_URL", "TRANSCODE_GPU_URL"), base))
        config.update(BACKEND_READ_ONLY_PREVIEW="false",
                      MONGODB_URI="mongodb://localhost:27017", MONGODB_DATABASE="fixture",
                      OSS_BUCKET="fixture", OSS_ENDPOINT="oss-cn-beijing.aliyuncs.com")
        event = {"requestContext": {"http": {"method": "GET", "path": "/video/getPublicVideoList"}},
                 "rawQueryString": "skip=0&limit=1"}
        with (patch.dict(os.environ, config, clear=True),
              patch.object(pymongo, "MongoClient", new=partial(client, connect=False)),
              patch.object(Collection, "find") as find,
              patch.object(Collection, "count_documents", return_value=0) as count,
              patch.object(Collection, "insert_one")):
            stage = "OSS dependency"
            importlib.import_module("oss2")
            stage = "runtime"
            module.get_runtime()
            stage = "dispatch"
            reply = module.handler(json.dumps(event).encode(), None)
            stage = "public query"
            find.assert_any_call({"visibility": "PUBLIC"})
            cursor = find.return_value.sort.return_value
            cursor.skip.assert_called_once_with(0)
            cursor.skip.return_value.limit.assert_called_once_with(1)
            count.assert_called_once_with({"visibility": "PUBLIC"})
            stage = "response"
            result = json.loads(reply["body"])
            if reply["statusCode"] != 200 or result["code"] != 0 or result["data"] != {"list": [], "total": 0}:
                raise ValueError
    except Exception:
        raise RuntimeError("Backend ZIP smoke failed at " + stage) from None


def web_smoke(task: Path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        env = {**os.environ, "PYTHONPATH": str(task), "PYTHONDONTWRITEBYTECODE": "1"}
        child = subprocess.Popen(
            [sys.executable, "-S", "-m", "uvicorn", "video_serverless.web:app", "--fd", str(listener.fileno()),
             "--log-level", "error"], cwd=task, env=env, pass_fds=(listener.fileno(),),
        )
        try:
            deadline = time.monotonic() + 10
            while True:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthCheck", timeout=0.5) as response:
                        assert response.read().startswith(b"ok ")
                    break
                except OSError:
                    if child.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError("ASGI candidate did not start") from None
                    time.sleep(0.05)
            request = urllib.request.Request(f"http://127.0.0.1:{port}/_prototype/empty",
                                             headers={"X-Prototype-Token": "isolated-build-probe"})
            with urllib.request.urlopen(request, timeout=2) as response:
                assert json.load(response) == {"ok": True}
        finally:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--flavor", choices=["handler", "web", "backend"], required=True)
    args = parser.parse_args()
    smoke(args.directory, args.flavor)
