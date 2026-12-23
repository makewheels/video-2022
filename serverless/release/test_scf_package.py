"""Exercise the export gate without installing Linux wheels."""

import json
import tempfile
from pathlib import Path

import check_reproducible as release
import pytest


@pytest.mark.parametrize("failure", [None, "commit", "digest", "verify", "smoke"])
def test_export(monkeypatch, failure):
    commit = "a" * 40
    events = []

    def build(repo, directory, flavor):
        events.append("build")
        directory.mkdir()
        archive = directory / "payload.zip"
        archive.write_bytes(b"changed" if failure == "digest" and len(events) == 2 else b"scf")
        manifest = {"flavor": flavor, "archive": {"sha256": release.file_hash(archive)}, "dependencies": []}
        (directory / "manifest.json").write_text(json.dumps(manifest))
        (directory / "requirements.txt").touch()
        return manifest

    def verify(repo, directory, expected, digest):
        events.append("verify")
        assert expected == commit
        if failure == "verify":
            raise release.ReleaseError("verify")
        return json.loads((directory / "manifest.json").read_text())

    def smoke(command, **kwargs):
        events.append("smoke")
        assert command[-2:] == ["--flavor", "scf"] and kwargs["check"]
        if failure == "smoke":
            raise release.ReleaseError("smoke")

    monkeypatch.setattr(release, "clean_head", lambda repo: commit)
    monkeypatch.setattr(release, "build", build)
    monkeypatch.setattr(release, "verify", verify)
    monkeypatch.setattr(release.subprocess, "run", smoke)
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="scf-export-", dir=root) as name:
        task = Path(name).resolve()
        assert task.parent == root and task.name.startswith("scf-export-")
        output = task / "release"
        repo = Path(__file__).resolve().parents[2]
        if failure:
            with pytest.raises(release.ReleaseError):
                release.check(repo, ["scf"], expected_commit="b" * 40 if failure == "commit" else commit,
                              output=output)
            assert not output.exists()
            return
        release.check(repo, ["scf"], expected_commit=commit, output=output)
        assert events == ["build", "build", "verify", "verify", "smoke"]
        files = ["payload.zip", "manifest.json", "requirements.txt"]
        assert {p.name for p in output.iterdir()} == {*files, "SHA256SUMS"}
        assert (output / "SHA256SUMS").read_text() == "".join(
            f"{release.file_hash(output / path)}  {path}\n" for path in files)
