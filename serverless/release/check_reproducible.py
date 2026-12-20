"""Build selected flavors twice and smoke only the extracted release bytes."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from build_release import build
from release_support import ENTRYPOINTS, ReleaseError, clean_head, file_hash, temporary_output
from verify_release import verify


def check(repo: Path, flavors=ENTRYPOINTS, *, expected_commit=None, output=None):
    repo = repo.resolve()
    commit = clean_head(repo)
    if expected_commit is not None and commit != expected_commit:
        raise ReleaseError("Checkout differs from expected commit")
    if output is not None:
        if not expected_commit or list(flavors) != ["scf"]:
            raise ReleaseError("Export requires SCF and an expected commit")
        output = output.resolve()
        temporary_output(output, repo)
    root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="video-release-ci-", dir=root) as name:
        task = Path(name).resolve()
        assert task.parent == root and task.name.startswith("video-release-ci-")
        results = []
        for flavor in flavors:
            first, second = task / (flavor + "-first"), task / (flavor + "-second")
            manifests = [build(repo, directory, flavor) for directory in [first, second]]
            if manifests[0]["archive"]["sha256"] != manifests[1]["archive"]["sha256"]:
                left, right = (item.get("files", {}) for item in manifests)
                changed = [k for k in sorted(left.keys() | right.keys()) if left.get(k) != right.get(k)]
                raise ReleaseError(f"ZIP is not reproducible: {flavor}; changed files: {changed[:10]}")
            for directory, manifest in zip([first, second], manifests, strict=True):
                verified = verify(repo, directory, commit, manifest["archive"]["sha256"])
                if verified != manifest or verified["flavor"] != flavor:
                    raise ReleaseError("Unexpected release manifest")
            # Ignore user site packages and PYTHONPATH: smoke cannot borrow installed dependencies.
            subprocess.run([sys.executable, "-I", "-S", str(repo / "serverless/release/smoke_release.py"),
                            "--directory", str(first), "--flavor", flavor], cwd=task, check=True)
            manifest = manifests[0]
            result = {"commit": commit, "flavor": flavor, "archive": manifest["archive"],
                      "dependencies": manifest["dependencies"], "reproducible": True, "smoke": "passed"}
            results.append(result)
            if output is not None:
                if clean_head(repo) != commit or file_hash(first / "payload.zip") != manifest["archive"]["sha256"]:
                    raise ReleaseError("Source or archive changed during smoke")
                sums = "".join(f"{file_hash(first / filename)}  {filename}\n"
                               for filename in ("payload.zip", "manifest.json", "requirements.txt"))
                (first / "SHA256SUMS").write_text(sums, encoding="ascii")
                first.rename(output)
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flavor", choices=ENTRYPOINTS)
    parser.add_argument("--expected-commit")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    check(Path(__file__).resolve().parents[2], [args.flavor] if args.flavor else ENTRYPOINTS,
          expected_commit=args.expected_commit, output=args.output)
