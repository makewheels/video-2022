"""Integrated backend packaging and safe rejection checks."""

import io
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import execute_backend_release as release  # noqa: E402
import smoke_release  # noqa: E402
from build_release import build  # noqa: E402


def test_backend_export_contains_runtime_only(monkeypatch, tmp_path):
    import build_release as builder

    monkeypatch.setattr(builder, "check_host", lambda: None)
    monkeypatch.setattr(builder, "clean_head", lambda repo: "a" * 40)
    monkeypatch.setattr(builder, "source_inputs", lambda *args: {
        "serverless/" + name: (ROOT / name).read_bytes()
        for name in ["pyproject.toml", "uv.lock", *("release/" + tool for tool in builder.TOOLS)]
    })
    commands = []
    monkeypatch.setattr(builder.subprocess, "run", lambda command, **kwargs: commands.append(command))

    class StopBuild(Exception):
        pass

    def stop(stage):
        raise StopBuild

    monkeypatch.setattr(builder, "dependency_payload", stop)
    with pytest.raises(StopBuild):
        build(ROOT.parent, tmp_path / "output", "backend")
    export, install = commands
    assert "backend" in export and "deployment" not in export
    assert "--require-hashes" in install and ":all:" in install
    import tomllib

    groups = tomllib.loads((ROOT / "pyproject.toml").read_text())["dependency-groups"]
    assert "oss2==2.18.4" in groups["backend"] and "pycryptodome>=3.20,<4" in groups["backend"]
    assert {install[i + 1] for i, arg in enumerate(install) if arg == "--no-binary"} == {"oss2", "crcmod"}


def test_backend_zip_runs_route(monkeypatch):
    from video_serverless import backend_runtime

    monkeypatch.setattr(backend_runtime, "_runtime", None)
    smoke_release.backend_smoke()


@pytest.mark.parametrize("status", [200, 500])
def test_smoke_rejects_without_body(monkeypatch, status):
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = status
    body = b'{"private":"sensitive","data":{"code":0}}'
    response.read.return_value = body
    if status == 500:
        response.side_effect = urllib.error.HTTPError("sensitive", status, "sensitive", {}, io.BytesIO(body))
    else:
        response.return_value = response
    monkeypatch.setattr(release.urllib.request, "urlopen", response)
    with pytest.raises(release.DeploymentError) as rejected:
        release.smoke("https://example.invalid")
    assert "sensitive" not in str(rejected.value)


def test_missing_sdk_fails_before_dispatch(monkeypatch):
    monkeypatch.setitem(sys.modules, "oss2", None)
    with pytest.raises(RuntimeError, match="^Backend ZIP smoke failed at OSS dependency$"):
        smoke_release.backend_smoke()


def test_mapped_fc_environment_builds_runtime(monkeypatch):
    from functools import partial

    import pymongo

    from video_serverless.backend_runtime import build_from_env

    settings = dict.fromkeys((
        "SPRING_MONGODB_DATABASE", "SPRING_MONGODB_USERNAME", "SPRING_MONGODB_PASSWORD",
        "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID", "ALIYUN_OSS_VIDEO_SECRET_KEY", "CALLBACK_SECRET",
        "PLAYBACK_SIGNATURE_SECRET", "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
    ), "fixture")
    settings.update(SPRING_MONGODB_HOST="localhost", ALIYUN_CF_TRANSCODE_CPU_URL=release.PLACEHOLDER,
                    ALIYUN_CF_TRANSCODE_GPU_URL=release.PLACEHOLDER)
    monkeypatch.setattr(pymongo, "MongoClient", partial(pymongo.MongoClient, connect=False))
    document = release.function_body(settings, "a" * 40, "b" * 64, b"", release.PLACEHOLDER)
    assert document["handler"] == "video_serverless.backend_fc.handler"
    assert document["runtime"] == "python3.12"
    assert build_from_env(document["environmentVariables"]).base_url == release.PLACEHOLDER
