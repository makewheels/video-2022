"""Exercise the SCF archive with local host binaries and no site packages."""

import os
import subprocess
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
from release_support import (  # noqa: E402
    ENTRYPOINTS,
    EXCLUDED,
    canonical_zip,
    file_hash,
    source_payload,
)


@pytest.fixture
def candidate():
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="scf-host-", dir=root) as name:
        task = Path(name).resolve()
        assert task.parent == root and task.name.startswith("scf-host-")
        yield task


def test_scf_extracted_smoke(candidate):
    assert ENTRYPOINTS["scf"] == "index.main_handler"
    src = ROOT / "src"
    inputs = {"serverless/src/" + path.relative_to(src).as_posix(): path.read_bytes()
              for path in (src / "video_serverless").rglob("*.py")
              if path.relative_to(src / "video_serverless").as_posix() not in EXCLUDED["scf"]}
    inputs["serverless/src/index.py"] = (src / "index.py").read_bytes()
    payload = source_payload(inputs)
    packages = ("pymongo dnspython boto3 botocore s3transfer jmespath python-dateutil tzdata urllib3").split()
    for package in packages:
        for path in distribution(package).files:
            if ".." not in path.parts and path.suffix != ".pyc" and ".dist-info" not in str(path):
                payload[path.as_posix()] = path.read_binary()
    archive = candidate / "payload.zip"
    canonical_zip(payload, archive)
    digest = file_hash(archive)
    canonical_zip(dict(reversed(payload.items())), archive)
    assert file_hash(archive) == digest
    command = [sys.executable, "-I", "-S", "-B", str(ROOT / "release/smoke_release.py"),
               "--directory", str(candidate), "--flavor", "scf"]
    env = {"TMPDIR": str(candidate)}
    if os.name == "nt":
        env.update(SystemRoot=os.environ["SystemRoot"], TEMP=str(candidate), TMP=str(candidate))
    smoke = subprocess.run(command, cwd=candidate, env=env, capture_output=True)
    assert smoke.returncode == 0, smoke.stderr.decode(errors="replace")
    assert b"fake-private-permission-detail" not in smoke.stdout + smoke.stderr
    for missing in ("index.py", "dns/__init__.py"):
        canonical_zip({k: v for k, v in payload.items() if k != missing}, archive)
        with pytest.raises(subprocess.CalledProcessError):
            subprocess.run(command, cwd=candidate, env=env, check=True)
