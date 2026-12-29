"""Integrated backend packaging and safe rejection checks."""

import io
import os
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import execute_backend_release as release  # noqa: E402
import smoke_release  # noqa: E402
from build_release import build  # noqa: E402


@pytest.mark.parametrize("flavor", ["backend", "scf"])
def test_backend_export_contains_runtime_only(monkeypatch, tmp_path, flavor):
    import build_release as builder

    monkeypatch.setattr(builder, "check_host", lambda: None)
    monkeypatch.setattr(builder, "clean_head", lambda repo: "a" * 40)
    monkeypatch.setattr(builder, "source_inputs", lambda *args: {
        "serverless/" + name: (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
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
        build(ROOT.parent, tmp_path / "output", flavor)
    export, install = commands
    assert "backend" in export and "deployment" not in export
    assert "--require-hashes" in install and ":all:" in install
    import tomllib

    groups = tomllib.loads((ROOT / "pyproject.toml").read_text())["dependency-groups"]
    assert any(item.startswith("boto3") for item in groups["backend"])
    assert not any(arg == "--no-binary" for arg in install)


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
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(RuntimeError, match="^Backend ZIP smoke failed at S3 dependency$"):
        smoke_release.backend_smoke()


def test_mapped_fc_environment_builds_runtime(monkeypatch):
    from functools import partial

    import pymongo

    from video_serverless.backend_runtime import build_from_env

    settings = dict.fromkeys((
        "SPRING_MONGODB_DATABASE", "SPRING_MONGODB_USERNAME", "SPRING_MONGODB_PASSWORD",
        "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID", "ALIYUN_OSS_VIDEO_SECRET_KEY", "CALLBACK_SECRET",
        "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
    ), "fixture")
    settings["BACKEND_READ_ONLY_PREVIEW"] = "false"
    settings[V2_KEY] = KEY
    settings.update(SPRING_MONGODB_HOST="localhost", ALIYUN_CF_TRANSCODE_CPU_URL=release.PLACEHOLDER,
                    ALIYUN_CF_TRANSCODE_GPU_URL=release.PLACEHOLDER)
    monkeypatch.setattr(pymongo, "MongoClient", partial(pymongo.MongoClient, connect=False))
    document = release.function_body(settings, "a" * 40, "b" * 64, b"", release.PLACEHOLDER)
    assert document["handler"] == "video_serverless.backend_fc.handler"
    assert document["runtime"] == "python3.13"
    assert build_from_env(document["environmentVariables"]).base_url == release.PLACEHOLDER


V2_KEY = "V2_PLAYBACK_SIGNATURE_SECRET"
KEY = "0123456789abcdef" * 4


@pytest.fixture
def backend_release(monkeypatch):
    env = dict.fromkeys((
        "FC_DEPLOY_AK_ID", "FC_DEPLOY_AK_SECRET", "SPRING_MONGODB_HOST", "SPRING_MONGODB_DATABASE",
        "SPRING_MONGODB_USERNAME", "SPRING_MONGODB_PASSWORD", "ALIYUN_OSS_VIDEO_ACCESS_KEY_ID",
        "ALIYUN_OSS_VIDEO_SECRET_KEY", "CALLBACK_SECRET", "ALIYUN_CF_TRANSCODE_CPU_URL",
        "ALIYUN_CF_TRANSCODE_GPU_URL", "ALIYUN_CF_TRANSCODE_INVOKE_SECRET",
    ), "fixture")
    env["BACKEND_READ_ONLY_PREVIEW"] = "false"
    env["PLAYBACK_SIGNATURE_SECRET"] = "cd" * 32

    def build_fixture(repo, directory, flavor):
        directory.mkdir()
        (directory / "payload.zip").write_bytes(b"archive")

    monkeypatch.setattr(release.os, "environ", env)
    monkeypatch.setattr(release, "actions_commit", lambda repo: "a" * 40)
    monkeypatch.setattr(release, "build", build_fixture)
    for name in ("required_ci", "verify", "Functions", "wait_active"):
        monkeypatch.setattr(release, name, MagicMock())
    monkeypatch.setattr(release.subprocess, "run", MagicMock())
    monkeypatch.setattr(release, "optional", MagicMock(side_effect=[None, {}, {}]))
    monkeypatch.setattr(release, "trigger_url", lambda functions: "https://fc.invalid")
    monkeypatch.setattr(release, "smoke", lambda url: 200)
    release.Functions.return_value.call.return_value = {"versionId": "1"}
    return env


@pytest.mark.parametrize("value", [None, "", " ", KEY[:-1], KEY + "0", "g" * 64, KEY + "\n", " " + KEY])
def test_invalid_v2_key_stops_before_fc(backend_release, capsys, value):
    if value is not None:
        backend_release[V2_KEY] = value
    with pytest.raises(release.DeploymentError, match=V2_KEY) as error:
        release.execute()
    release.Functions.assert_not_called()
    captured = capsys.readouterr()
    if value and value.strip():
        assert value not in str(error.value) + captured.out + captured.err


def test_v2_releases_preserve_playback_until_rotation(backend_release, capsys):
    from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
    from video_serverless.ports.playback_signatures import AccessClaim

    rotated = "ab" * 32
    for secret in (KEY, KEY, rotated):
        backend_release[V2_KEY] = secret
        release.execute()
    calls = release.Functions.return_value.call.call_args_list
    bodies = [call.kwargs["body"] for call in calls if call.args[0] in {"create_function", "update_function"}]
    environments = [body["environmentVariables"] for body in bodies]
    assert all(env["BACKEND_READ_ONLY_PREVIEW"] == "false" for env in environments)
    keys = [env["PLAYBACK_SIGNATURE_SECRET"] for env in environments]
    assert keys == [KEY] * 4 + [rotated] * 2
    assert all(V2_KEY not in env for env in environments)
    claim = AccessClaim("video", "client", "session", "720", "file", "1000", "nonce")
    first, second, third = [HmacAccessSignatures(key, lambda: 1000) for key in keys[1::2]]
    signature = first.sign(claim)
    assert second.verify(claim, signature)
    assert not third.verify(claim, signature)
    captured = capsys.readouterr()
    for secret in (KEY, rotated, backend_release["PLAYBACK_SIGNATURE_SECRET"]):
        assert secret not in captured.out + captured.err


def test_preview_execute_only_needs_reader_and_deployer(backend_release):
    backend_release.clear()
    backend_release.update(FC_DEPLOY_AK_ID="id", FC_DEPLOY_AK_SECRET="fixture",
                           V2_PREVIEW_MONGODB_URI="mongodb://reader:fixture@localhost",
                           V2_PREVIEW_MONGODB_DATABASE="fixture", V2_PREVIEW_COVER_BASE_URL="https://covers.invalid")
    release.execute()
    environments = [call.kwargs["body"]["environmentVariables"]
                    for call in release.Functions.return_value.call.call_args_list
                    if call.args[0] in {"create_function", "update_function"}]
    assert environments == [release.runtime_env(backend_release, release.PLACEHOLDER)] * 2


def test_preview_zip_cold_start():
    from release_support import canonical_zip

    source = ROOT / "src"
    payload = {path.relative_to(source).as_posix(): path.read_bytes()
               for path in (source / "video_serverless").rglob("*.py")}
    # Load the working tree package from the archive, using installed host dependencies.
    script = """
import os
import sys
sys.path[:0] = sys.argv[1:]
from video_serverless import backend_fc
from smoke_release import preview_smoke
assert backend_fc.__file__.startswith(sys.argv[1] + os.sep)
preview_smoke(backend_fc)
"""
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(dir=root, prefix="preview-zip-") as task:
        directory = Path(task).resolve()
        assert directory.parent == root and directory.name.startswith("preview-zip-")
        archive = directory / "payload.zip"
        canonical_zip(payload, archive)
        env = {"TMPDIR": str(root)}
        if os.name == "nt":
            env.update(SystemRoot=os.environ["SystemRoot"], TEMP=str(root), TMP=str(root))
        subprocess.run([sys.executable, "-I", "-B", "-c", script, str(archive), str(ROOT / "release")],
                       check=True, cwd=directory, env=env)


def test_preview_missing_reader_never_uses_legacy(backend_release):
    backend_release.pop("BACKEND_READ_ONLY_PREVIEW")
    backend_release[V2_KEY] = KEY
    with pytest.raises(release.DeploymentError, match="V2_PREVIEW_MONGODB_URI"):
        release.execute()
    release.Functions.assert_not_called()


def test_smoke_rejects_code_without_page(monkeypatch):
    response = MagicMock(status=200)
    response.read.return_value = b'{"code":0}'
    monkeypatch.setattr(release.urllib.request, "urlopen", MagicMock(return_value=response))
    response.__enter__.return_value = response
    with pytest.raises(release.DeploymentError):
        release.smoke("https://example.invalid")
