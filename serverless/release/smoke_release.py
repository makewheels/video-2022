"""Exercise unpacked release candidates locally."""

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
from unittest.mock import patch

# -I ignores the script directory; add only the committed tool directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from preview_smoke import preview_smoke  # noqa: E402
from release_support import ENTRYPOINTS, read_zip  # noqa: E402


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
        elif flavor == "scf":
            if os.name == "nt":
                # Release Windows DLL handles before the parent removes the extracted package.
                subprocess.run([
                    sys.executable, "-I", "-S", "-B", "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "from smoke_release import Path, scf_smoke; "
                    "sys.path[0] = sys.argv[2]; scf_smoke(Path(sys.argv[2]))",
                    str(Path(__file__).resolve().parent), str(task),
                ], check=True)
            else:
                scf_smoke(task)
        elif flavor == "watch":
            watch_smoke(task)
        elif flavor == "backend":
            try:
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"boto3\.")
                    backend_smoke()
            except RuntimeError as error:
                sys.exit(str(error))
            assert "fastapi" not in sys.modules
        else:
            web_smoke(task)
        # Import native modules so pure-Python fallbacks cannot hide bad wheels.
        if flavor != "scf":  # scf_smoke already checks both native modules.
            importlib.import_module("bson._cbson")
        if flavor == "web":
            importlib.import_module("pydantic_core._pydantic_core")
    print(f"{sys.platform} ZIP smoke passed: {flavor}")


def scf_smoke(task):
    if not (sys.flags.isolated and sys.flags.no_site and __debug__):
        raise RuntimeError("Run smoke with -I -S and assertions enabled")

    def deny_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("SCF smoke requires offline execution")

    sys.addaudithook(deny_network)
    sys.path.remove(str(Path(__file__).resolve().parent))
    with patch.dict(os.environ, {"BACKEND_READ_ONLY_PREVIEW": "true"}, clear=True):
        module = importlib.import_module("index")
        assert Path(module.__file__) == task / "index.py"
        for name in ("video_serverless.backend_scf", "pymongo", "dns", "bson._cbson", "pymongo._cmessage",
                     "boto3", "botocore.config"):
            dependency = importlib.import_module(name)
            assert Path(dependency.__file__).resolve().is_relative_to(task)
        preview_smoke(module, scf=True)


def watch_smoke(task):
    if not (sys.flags.isolated and sys.flags.no_site and __debug__):
        raise RuntimeError("Run smoke with -I -S and assertions enabled")

    def deny_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("Watch smoke requires offline execution")

    sys.addaudithook(deny_network)
    sys.path.remove(str(Path(__file__).resolve().parent))
    config = {"db": "fixture", "pw": "fixture", "id": "fixture", "secret": "fixture",
              "signature": "fixture", "prefix": "videos/fixture/", "watch": "FIXTURE", "vid": "v_fixture"}
    with patch.dict(os.environ, {"WATCH_CFG": json.dumps(config)}, clear=True):
        module = importlib.import_module("watch")
        assert Path(module.__file__) == task / "watch.py"
        for name in ("video_serverless.backend_scf", "pymongo", "boto3", "botocore.config"):
            dependency = importlib.import_module(name)
            assert Path(dependency.__file__).resolve().is_relative_to(task)
        page = module.main({"path": "/watch/", "httpMethod": "GET", "queryString": {"v": "FIXTURE"}}, None)
        assert page["statusCode"] == 200 and "OneClick Video" in page["body"]
        asset = module.main({"path": "/watch/player.js", "httpMethod": "GET"}, None)
        assert asset["statusCode"] == 200 and len(asset["body"]) > 1000
        missing = module.main({"path": "/watch/other", "httpMethod": "GET"}, None)
        assert missing["statusCode"] == 404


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
            stage = "S3 dependency"
            importlib.import_module("boto3")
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
    parser.add_argument("--flavor", choices=ENTRYPOINTS, required=True)
    args = parser.parse_args()
    smoke(args.directory, args.flavor)
