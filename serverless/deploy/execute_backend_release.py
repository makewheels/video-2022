"""Actions-only release of the integrated backend to the isolated dev FC function."""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "release"))

from build_release import build  # noqa: E402
from cloud_transport import Functions  # noqa: E402
from deployment_service import optional  # noqa: E402
from execute_release import actions_commit, required_ci  # noqa: E402
from release_plan import DeploymentError  # noqa: E402
from release_support import file_hash  # noqa: E402
from verify_release import verify  # noqa: E402

FUNCTION = "video-2022-dev-backend"
HANDLER = "video_serverless.backend_fc.handler"
TRIGGER = "backend-http"
PLACEHOLDER = "https://backend.invalid"


def required_env(*names):
    missing = [name for name in names if not os.environ.get(name, "").strip()]
    if missing:
        raise DeploymentError("Missing backend release configuration: " + ", ".join(missing))
    return {name: os.environ[name] for name in names}


def mongo_uri(settings):
    database = settings["SPRING_MONGODB_DATABASE"]
    return "mongodb://{}:{}@{}:{}/?authSource={}".format(
        quote_plus(settings["SPRING_MONGODB_USERNAME"]), quote_plus(settings["SPRING_MONGODB_PASSWORD"]),
        settings["SPRING_MONGODB_HOST"], settings.get("SPRING_MONGODB_PORT", "27017"), quote_plus(database))


def watch_options(settings):
    options = {}
    base = settings.get("PUBLIC_BASE_URL", "").strip()
    if base:
        if base not in {"https://fc.oneclick.video", "https://fc.oneclick.video/"}:
            raise DeploymentError("Only the fc.oneclick.video public origin may override the FC URL")
        options["PUBLIC_BASE_URL"] = base.rstrip("/")
    for key in ("ENABLE_WATCH_LOG", "ENABLE_FEISHU_WATCH_NOTIFY"):
        value = settings.get(key, "false").strip().lower()
        if value not in {"true", "false"}:
            raise DeploymentError("Expected true or false for " + key)
        if value != "true":
            return options
        if key == "ENABLE_FEISHU_WATCH_NOTIFY":
            names = ("VIDEO_FEISHU_APP_ID", "VIDEO_FEISHU_APP_SECRET", "VIDEO_FEISHU_CHAT_ID")
            if not all(settings.get(name, "").strip() for name in names):
                return options
            options.update({name: settings[name].strip() for name in names})
        options[key] = value
    return options


def release_options(settings):
    key = "BACKEND_READ_ONLY_PREVIEW"
    value = settings.get(key, "true").strip().lower()
    if value not in {"true", "false"}:
        raise DeploymentError("Expected true or false for " + key)
    if value == "true":
        return {key: value}
    return {key: value, **watch_options(settings)}


def checked_origin(base):
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or parsed.hostname.rstrip(".") in {"oneclick.video", "www.oneclick.video"}):
        raise DeploymentError("Invalid backend origin")
    return base.rstrip("/")


def playback_secret(settings):
    secret = settings.get("V2_PLAYBACK_SIGNATURE_SECRET", "")
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise DeploymentError("V2_PLAYBACK_SIGNATURE_SECRET requires 64 lowercase hex characters")
    return secret


PREVIEW_KEYS = ("V2_PREVIEW_MONGODB_URI", "V2_PREVIEW_MONGODB_DATABASE", "V2_PREVIEW_COVER_BASE_URL")


def preview_settings(settings):
    missing = [key for key in PREVIEW_KEYS if not settings.get(key, "").strip()]
    if missing:
        raise DeploymentError("Missing preview configuration: " + ", ".join(missing))
    result = {key: settings[key] for key in PREVIEW_KEYS}
    result["V2_PREVIEW_COVER_BASE_URL"] = checked_origin(result["V2_PREVIEW_COVER_BASE_URL"])
    return result


def runtime_env(settings, base):
    options = release_options(settings)
    if options["BACKEND_READ_ONLY_PREVIEW"] == "true":
        checked_origin(base)
        return {**preview_settings(settings), **options, "BACKEND_HTTP_ONLY": "true"}
    base = checked_origin(options.pop("PUBLIC_BASE_URL", base))
    return {
        "MONGODB_URI": mongo_uri(settings), "MONGODB_DATABASE": settings["SPRING_MONGODB_DATABASE"],
        "OSS_BUCKET": "video-2022-dev", "OSS_ENDPOINT": "oss-cn-beijing.aliyuncs.com",
        "OSS_ACCESS_KEY_ID": settings["ALIYUN_OSS_VIDEO_ACCESS_KEY_ID"],
        "OSS_ACCESS_KEY_SECRET": settings["ALIYUN_OSS_VIDEO_SECRET_KEY"],
        "CALLBACK_SECRET": settings["CALLBACK_SECRET"],
        "PUBLIC_BASE_URL": base, "COVER_ACCESS_BASE_URL": base, "INTERNAL_BASE_URL": base,
        "PLAYBACK_SIGNATURE_SECRET": playback_secret(settings),
        "TRANSCODE_CPU_URL": settings["ALIYUN_CF_TRANSCODE_CPU_URL"],
        "TRANSCODE_GPU_URL": settings["ALIYUN_CF_TRANSCODE_GPU_URL"],
        "TRANSCODE_INVOKE_SECRET": settings["ALIYUN_CF_TRANSCODE_INVOKE_SECRET"],
        **options,
        "BACKEND_HTTP_ONLY": "true",
        "BACKEND_TIMEZONE": "Asia/Shanghai",
    }


def function_body(settings, commit, sha256, archive, base):
    return {
        "functionName": FUNCTION, "runtime": "python3.12", "handler": HANDLER,
        "description": f"git={commit};sha256={sha256}", "code": {"zipFile": base64.b64encode(archive).decode()},
        "cpu": 0.5, "memorySize": 1024, "diskSize": 512, "timeout": 60,
        "instanceConcurrency": 1, "internetAccess": True,
        "environmentVariables": runtime_env(settings, base),
    }


def trigger_url(functions):
    existing = optional(functions, "get_trigger", FUNCTION, TRIGGER)
    if existing is None:
        config = {"authType": "anonymous", "methods": ["GET", "POST"]}
        functions.call("create_trigger", FUNCTION, body={
            "triggerName": TRIGGER, "triggerType": "http", "qualifier": "LATEST",
            "description": "Integrated backend; anonymous HTTP for the isolated dev demo",
            "triggerConfig": json.dumps(config)})
        existing = functions.call("get_trigger", FUNCTION, TRIGGER)
    remote = json.loads(existing.get("triggerConfig", "null") or "null")
    if not isinstance(remote, dict) or remote.get("authType") != "anonymous":
        raise DeploymentError("Existing trigger is not the anonymous backend declaration")
    url = (existing.get("httpTrigger") or {}).get("urlInternet")
    if not url or not url.startswith("https://"):
        raise DeploymentError("FC trigger has no HTTPS internet URL")
    return checked_origin(url)


def wait_active(functions, commit, sha256):
    expected = f"git={commit};sha256={sha256}"
    for _ in range(60):
        config = functions.call("get_function", FUNCTION, query={})
        if config.get("description") != expected:
            raise DeploymentError("FC function description differs from the released identity")
        if config.get("state") == "Failed" or config.get("lastUpdateStatus") == "Failed":
            raise DeploymentError("FC function update failed")
        if config.get("state") in {None, "Active"} and config.get("lastUpdateStatus") in {None, "Successful"}:
            return
        time.sleep(2)
    raise DeploymentError("FC function update did not become ready")


def smoke(url):
    target = url.rstrip("/") + "/video/getPublicVideoList?skip=0&limit=1"
    try:
        with urllib.request.urlopen(target, timeout=60) as response:
            data = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        raise DeploymentError(f"Backend smoke HTTP {error.code}") from None
    except OSError:
        raise DeploymentError("Backend smoke transport failed") from None
    try:
        result = json.loads(data)
    except ValueError:
        raise DeploymentError("Backend smoke invalid JSON") from None
    code = result.get("code") if isinstance(result, dict) else None
    page = result.get("data") if isinstance(result, dict) else None
    if (status != 200 or type(code) is not int or code != 0 or not isinstance(page, dict)
            or not isinstance(page.get("list"), list) or type(page.get("total")) is not int
            or page["total"] < 0):
        raise DeploymentError("Backend smoke response rejected")
    return status


def execute():
    settings = release_options(os.environ)
    if settings["BACKEND_READ_ONLY_PREVIEW"] == "true":
        settings.update(preview_settings(os.environ))
    else:
        settings["V2_PLAYBACK_SIGNATURE_SECRET"] = playback_secret(os.environ)
        settings.update(required_env(
            "SPRING_MONGODB_HOST", "SPRING_MONGODB_DATABASE", "SPRING_MONGODB_USERNAME",
            "SPRING_MONGODB_PASSWORD", "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID", "ALIYUN_OSS_VIDEO_SECRET_KEY",
            "CALLBACK_SECRET", "ALIYUN_CF_TRANSCODE_CPU_URL", "ALIYUN_CF_TRANSCODE_GPU_URL",
            "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
        ))
    repo = Path(__file__).resolve().parents[2]
    commit = actions_commit(repo)
    required_ci(commit)
    deploy = required_env("FC_DEPLOY_AK_ID", "FC_DEPLOY_AK_SECRET")
    functions = Functions(deploy["FC_DEPLOY_AK_ID"], deploy["FC_DEPLOY_AK_SECRET"])
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="video-backend-release-", dir=root) as name:
        task = Path(name).resolve()
        directory = task / "release"
        build(repo, directory, "backend")
        sha256 = file_hash(directory / "payload.zip")
        verify(repo, directory, commit, sha256)
        subprocess.run([sys.executable, "-I", "-S", str(repo / "serverless/release/smoke_release.py"),
                        "--directory", str(directory), "--flavor", "backend"], check=True, cwd=task)
        archive = (directory / "payload.zip").read_bytes()

    document = function_body(settings, commit, sha256, archive, PLACEHOLDER)
    existing = optional(functions, "get_function", FUNCTION, query={})
    if existing is None:
        try:
            functions.call("create_function", body=document)
        except Exception:
            from alibabacloud_fc20230330 import models
            request = models.CreateFunctionRequest().from_map({"body": document})
            try:
                functions.client.create_function(request)
            except Exception:
                raise DeploymentError("create_function rejected") from None
    else:
        functions.call("update_function", FUNCTION, body={key: value for key, value in document.items()
                                                          if key != "functionName"})
    wait_active(functions, commit, sha256)
    url = trigger_url(functions)
    document = function_body(settings, commit, sha256, archive, url)
    functions.call("update_function", FUNCTION, body={key: value for key, value in document.items()
                                                      if key != "functionName"})
    wait_active(functions, commit, sha256)
    version = functions.call("publish_function_version", FUNCTION, body={"description": document["description"]})
    status = smoke(url)
    receipt = {"component": "video-serverless-backend", "environment": "dev", "function": FUNCTION,
               "commit": commit, "sha256": sha256, "version": version.get("versionId"),
               "triggerUrl": url, "smoke": status}
    data = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    output = os.environ.get("RECEIPT_OUTPUT")
    if output:
        Path(output).write_text(data)
    print(data)


if __name__ == "__main__":
    try:
        execute()
    except Exception as error:
        message = str(error) if isinstance(error, DeploymentError) else type(error).__name__
        sys.exit("Backend deployment rejected: " + message + "\n")