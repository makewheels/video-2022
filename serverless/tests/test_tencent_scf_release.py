import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import tencent_scf_release as rel  # noqa: E402

COMMIT = "a" * 40


def make_zip(marker=b"old"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("index.py", b"def main_handler(e, c=None):\n    return {}\n")
        zf.writestr("marker.txt", marker)
    return buf.getvalue()


OLD_ZIP = make_zip(b"old")
NEW_ZIP = make_zip(b"new")
OLD_SHA = hashlib.sha256(OLD_ZIP).hexdigest()
NEW_SHA = hashlib.sha256(NEW_ZIP).hexdigest()


@pytest.fixture
def release_dir(tmp_path):
    directory = tmp_path / "release"
    directory.mkdir()
    (directory / "payload.zip").write_bytes(NEW_ZIP)
    manifest = {
        "flavor": "scf", "entrypoint": "index.main_handler", "commit": COMMIT,
        "target": {"os": "linux", "architecture": "x86_64", "python": "3.13.11"},
        "archive": {"name": "payload.zip", "sha256": NEW_SHA, "size": len(NEW_ZIP)},
    }
    (directory / "manifest.json").write_text(json.dumps(manifest))
    return directory


class FakeFunctions:
    def __init__(self):
        self.current_zip = OLD_ZIP
        self.env = {
            "OSS_BUCKET": "video-2022-dev", "OSS_ENDPOINT": "oss-cn-beijing.aliyuncs.com",
            "OSS_ACCESS_KEY_ID": "AKIDsecret", "OSS_ACCESS_KEY_SECRET": "OSS-SECRET-SENTINEL",
            "MONGODB_URI": "mongodb://user:PASS-SENTINEL@host/db",
        }
        self.cls_logset = ""
        self.cls_topic = ""
        self.mod = 0
        self.versions = []
        self.code_updates = []
        self.env_updates = []
        self.cleanups = 0
        self.corrupt_next_download = False

    def _bump(self):
        self.mod += 1

    def mod_time(self):
        return f"2026-12-26 12:{self.mod // 60:02d}:{self.mod % 60:02d}"

    def get(self, name):
        assert name == rel.FUNCTION_NAME
        return {
            "FunctionName": name, "Status": "Active", "ModTime": self.mod_time(),
            "Runtime": "Python3.13", "Timeout": 60, "MemorySize": 1024,
            "ClsLogsetId": self.cls_logset, "ClsTopicId": self.cls_topic,
            "Environment": {"Variables": [{"Key": k, "Value": v} for k, v in self.env.items()]},
        }

    def address(self, name):
        sha = hashlib.sha256(self.current_zip).hexdigest()
        return {"Url": "https://cos.invalid/pkg.zip", "CodeSha256": sha}

    def download(self, url):
        assert url.startswith("https://")
        if self.corrupt_next_download:
            self.corrupt_next_download = False
            return b"corrupted-remote-bytes"
        return self.current_zip

    def update_code(self, name, archive, handler="index.main_handler"):
        assert name == rel.FUNCTION_NAME
        self.code_updates.append(hashlib.sha256(archive).hexdigest())
        self.current_zip = archive
        self._bump()

    def update_environment(self, name, variables, *, timeout, memory_size):
        assert name == rel.FUNCTION_NAME
        self.env_updates.append(dict(variables))
        self.env = dict(variables)
        self._bump()

    def publish_version(self, name, description):
        self.versions.append(description)
        return str(len(self.versions))

    def cleanup_staged(self):
        self.cleanups += 1

    def wait_active(self, name, *, previous_mod_time=None):
        info = self.get(name)
        assert info["ModTime"] != previous_mod_time
        return info


def fake_request_ok(url, *, method="GET", headers=None, body=None, timeout=30):
    headers = headers or {}
    path = url.split("serverless.oneclick.video", 1)[1]
    if "oneclick.video" == headers.get("X-Forwarded-Host"):
        return 421, "Misdirected request"
    if method != "GET":
        return 403, "Read-only preview"
    if path == "/healthz":
        return 200, '{"status":"ok"}'
    if path == "/healthCheck":
        return 200, "ok 1798000000000"
    if path.startswith("/video/getPublicVideoList"):
        return 200, '{"code":0,"message":"success","data":{"list":[],"total":3}}'
    return 403, "Read-only preview"


@pytest.mark.parametrize("kwargs,match", [
    ({"expected_commit": "short"}, "40-hex"),
    ({"expected_commit": "b" * 40}, "commit differs"),
])
def test_load_release_rejects_bad_commit(release_dir, kwargs, match):
    with pytest.raises(rel.ReleaseRejected, match=match):
        rel.load_release(release_dir, kwargs["expected_commit"])


def test_load_release_rejects_tampered_zip(release_dir):
    (release_dir / "payload.zip").write_bytes(b"tampered")
    with pytest.raises(rel.ReleaseRejected, match="digest or size"):
        rel.load_release(release_dir, COMMIT)


@pytest.mark.parametrize("url", ["https://oneclick.video", "http://serverless.oneclick.video",
                                 "https://user:pw@serverless.oneclick.video"])
def test_checked_base_url_guards_legacy_and_credentials(url):
    with pytest.raises(rel.ReleaseRejected):
        rel.checked_base_url(url)


def test_deploy_success_backs_up_snapshots_and_writes_secret_free_receipt(release_dir, tmp_path):
    fns = FakeFunctions()
    receipt_path = tmp_path / "receipt.json"
    receipt = rel.deploy(fns, release_dir, COMMIT, backup_dir=tmp_path / "backup",
                         receipt_path=receipt_path, download=fns.download, request=fake_request_ok)
    assert receipt["status"] == "deployed" and receipt["sha256"] == NEW_SHA
    assert receipt["version"] == "2" and receipt["preDeployVersion"] == "1"
    assert fns.current_zip == NEW_ZIP and len(fns.code_updates) == 1 and fns.cleanups == 1
    backup_files = list((tmp_path / "backup").glob("previous-*.zip"))
    assert len(backup_files) == 1 and backup_files[0].read_bytes() == OLD_ZIP
    on_disk = receipt_path.read_text()
    assert "OSS-SECRET-SENTINEL" not in on_disk and "PASS-SENTINEL" not in on_disk
    assert receipt["smoke"]["preview_gates"] is False


def test_deploy_smoke_failure_auto_rolls_back_old_zip(release_dir, tmp_path):
    fns = FakeFunctions()
    fns.env["BACKEND_READ_ONLY_PREVIEW"] = "true"
    receipt_path = tmp_path / "receipt.json"

    def flaky_request(url, **kwargs):
        if fns.current_zip == NEW_ZIP and "getPublicVideoList" in url and kwargs.get("method", "GET") == "GET":
            return 500, "boom"
        return fake_request_ok(url, **kwargs)

    with pytest.raises(rel.ReleaseRejected, match="previous SCF code restored"):
        rel.deploy(fns, release_dir, COMMIT, receipt_path=receipt_path,
                   download=fns.download, request=flaky_request, sleep=lambda s: None)
    assert fns.current_zip == OLD_ZIP
    assert fns.code_updates == [NEW_SHA, OLD_SHA]
    assert len(fns.versions) == 2
    assert fns.versions[-1].startswith("auto-rollback")
    assert not any(v.startswith("git=") for v in fns.versions)  # broken code never tagged as a release
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == "rolled_back" and receipt["restoredSha256"] == OLD_SHA


def test_deploy_remote_sha_mismatch_triggers_rollback(release_dir):
    fns = FakeFunctions()

    def always_corrupt_download(url):
        if fns.current_zip == NEW_ZIP:
            return b"wrong-bytes"
        return fns.current_zip

    with pytest.raises(rel.ReleaseRejected):
        rel.deploy(fns, release_dir, COMMIT, download=always_corrupt_download,
                   request=fake_request_ok, sleep=lambda s: None)
    assert fns.current_zip == OLD_ZIP


def test_deploy_refuses_cls_billing_before_mutating(release_dir):
    fns = FakeFunctions()
    fns.cls_logset = "logset-id"
    with pytest.raises(rel.ReleaseRejected, match="CLS"):
        rel.deploy(fns, release_dir, COMMIT, download=fns.download, request=fake_request_ok)
    assert fns.code_updates == [] and fns.versions == []


def test_deploy_refuses_runtime_mismatch_before_mutating(release_dir):
    fns = FakeFunctions()

    def old_runtime(name):
        info = FakeFunctions.get(fns, name)
        info["Runtime"] = "Python3.12"
        return info

    fns.get = old_runtime
    with pytest.raises(rel.ReleaseRejected, match="runtime"):
        rel.deploy(fns, release_dir, COMMIT, download=fns.download, request=fake_request_ok)
    assert fns.code_updates == [] and fns.versions == []


def test_rollback_restores_exact_zip_and_checks_hash(tmp_path):
    fns = FakeFunctions()
    fns.current_zip = NEW_ZIP
    fns._bump()
    backup = tmp_path / "backup.zip"
    backup.write_bytes(OLD_ZIP)
    receipt = rel.rollback(fns, backup, OLD_SHA, download=fns.download, request=fake_request_ok)
    assert receipt["status"] == "rolled_back" and fns.current_zip == OLD_ZIP

    fns.current_zip = NEW_ZIP
    with pytest.raises(rel.ReleaseRejected, match="mismatch"):
        rel.rollback(fns, backup, "0" * 64, download=fns.download, request=fake_request_ok)
    assert fns.current_zip == NEW_ZIP


def preview_environ():
    return {
        "V2_PREVIEW_MONGODB_URI": "mongodb://previewUser:PREVIEW-PASS@host:27017/video-2022?authSource=admin",
        "V2_PREVIEW_MONGODB_DATABASE": "video-2022",
        "V2_PREVIEW_COVER_OSS_SIGNING": "true",
    }


def test_configure_preview_dry_run_and_apply_are_secret_free():
    fns = FakeFunctions()
    plan = rel.configure_preview(fns, preview_environ(), apply=False)
    assert plan["applied"] is False and "BACKEND_READ_ONLY_PREVIEW" in plan["changedKeys"]
    assert fns.env_updates == [] and "BACKEND_READ_ONLY_PREVIEW" not in fns.env

    receipt = rel.configure_preview(fns, preview_environ(), apply=True, request=fake_request_ok)
    assert receipt["applied"] is True and receipt["smoke"]["preview_gates"] is True
    assert fns.env["BACKEND_READ_ONLY_PREVIEW"] == "true"
    assert fns.env["OSS_ACCESS_KEY_SECRET"] == "OSS-SECRET-SENTINEL"
    text = json.dumps(receipt)
    assert "PREVIEW-PASS" not in text and "previewUser" not in text


def test_configure_preview_smoke_failure_restores_prior_env():
    fns = FakeFunctions()

    def broken(url, **kwargs):
        if "/healthCheck" in url:
            return 500, "not ready"
        return fake_request_ok(url, **kwargs)

    prior = dict(fns.env)
    with pytest.raises(rel.ReleaseRejected, match="previous environment restored"):
        rel.configure_preview(fns, preview_environ(), apply=True, request=broken, sleep=lambda s: None)
    assert fns.env == prior and len(fns.env_updates) == 2


def test_configure_preview_validates_inputs_and_existing_oss():
    fns = FakeFunctions()
    with pytest.raises(rel.ReleaseRejected, match="MONGODB_URI"):
        rel.configure_preview(fns, {"V2_PREVIEW_MONGODB_URI": "not-a-uri",
                                    "V2_PREVIEW_MONGODB_DATABASE": "video-2022"})
    fns.env.pop("OSS_ACCESS_KEY_SECRET")
    with pytest.raises(rel.ReleaseRejected, match="OSS configuration"):
        rel.configure_preview(fns, preview_environ(), apply=True)
    assert fns.env_updates == []


def test_cli_main_success_and_safe_error_output(release_dir, tmp_path, capsys, monkeypatch):
    fns = FakeFunctions()
    monkeypatch.setattr(rel, "download_url", fns.download)
    monkeypatch.setattr(rel, "http_request", fake_request_ok)
    receipt = tmp_path / "cli-receipt.json"
    rc = rel.main(["--mode", "deploy", "--release-dir", str(release_dir), "--expected-commit", COMMIT,
                   "--receipt", str(receipt)],
                  functions=fns, environ={"TENCENTCLOUD_SECRET_ID": "x", "TENCENTCLOUD_SECRET_KEY": "y"})
    assert rc == 0 and json.loads(capsys.readouterr().out)["status"] == "deployed"

    with pytest.raises(SystemExit) as exc:
        rel.main(["--mode", "rollback", "--backup-zip", str(tmp_path / "missing.zip"),
                  "--expected-sha256", "bad"], functions=fns)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "expected-sha256" not in err or "SHA256" in err


def test_cli_main_hides_unexpected_exception_details(capsys):
    class Broken:
        def get(self, name):
            raise OSError("mongodb://user:TOPSECRET@host connection refused")

    with pytest.raises(SystemExit) as exc:
        rel.main(["--mode", "configure-preview"], functions=Broken(), environ=preview_environ())
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "OSError" in err and "TOPSECRET" not in err


def test_workflows_keep_java_deploy_isolated_from_scf_changes():
    workflows = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    java_deploy = (workflows / "deploy.yml").read_text(encoding="utf-8")
    lines = java_deploy.splitlines()
    start = next(i for i, line in enumerate(lines) if "paths-ignore:" in line)
    ignore_lines = []
    for line in lines[start + 1:]:
        if not line.strip().startswith("- "):
            break
        ignore_lines.append(line.strip())
    ignore_block = "\n".join(ignore_lines)
    assert "'.github/workflows/deploy-scf.yml'" in ignore_block
    assert "'.github/workflows/ci.yml'" in ignore_block
    assert "'serverless/**'" in ignore_block
    assert "'docs/**'" in ignore_block
    assert "'*.md'" in ignore_block
    assert "'cli/**'" in ignore_block

    scf_workflow = (workflows / "deploy-scf.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in scf_workflow and "\n  push:" not in scf_workflow
    assert "github.ref == 'refs/heads/master'" in scf_workflow
    assert "project-slug: video-2022-secrets" in scf_workflow and "secret-path: /tencent-scf" in scf_workflow
