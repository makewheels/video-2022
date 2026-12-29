"""Deploy, roll back, or configure read-only preview on Tencent SCF video-2022-backend (stdlib only).

Safety invariants:
- Fixed target function video-2022-backend in ap-beijing; never touches Java or legacy domains.
- CLS logset/topic must stay empty before and after every change (no paid log billing).
- Pre-deploy immutable PublishVersion snapshot plus in-memory/local prior ZIP for exact rollback.
- Post-update remote ZIP SHA256 check and HTTP smoke; deploy auto-rolls back code on failure.
- Receipts and stdout contain only metadata and environment KEY names, never secret values.
"""

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from tencent_scf_api import (
    STAGING_COS_BUCKET,
    CosBucket,
    ScfApiError,
    ScfFunctions,
    Tc3Client,
    download_url,
    http_request,
)

FUNCTION_NAME = "video-2022-backend"
REGION = "ap-beijing"
DEFAULT_BASE_URL = "https://serverless.oneclick.video"
LEGACY_HOSTS = {"oneclick.video", "www.oneclick.video"}
HANDLER = "index.main_handler"


class ReleaseRejected(ValueError):
    """Expected policy, verification, or smoke rejection safe to show to operators."""


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def checked_base_url(base_url):
    parsed = urlsplit(base_url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment or parsed.port not in (None, 443)
            or parsed.hostname.lower().rstrip(".") in LEGACY_HOSTS):
        raise ReleaseRejected("Smoke base URL must be an HTTPS non-legacy origin")
    return base_url.rstrip("/")


def env_dict(info):
    variables = (info.get("Environment") or {}).get("Variables") or []
    return {item["Key"]: item["Value"] for item in variables}


def require_cls_disabled(info):
    if info.get("ClsLogsetId") or info.get("ClsTopicId"):
        raise ReleaseRejected("Refusing SCF changes while paid CLS logset/topic is attached")


def expected_runtime(manifest):
    version = (manifest.get("target") or {}).get("python", "")
    parts = version.split(".")
    if len(parts) < 2 or not all(part.isdigit() for part in parts[:2]):
        raise ReleaseRejected("Release manifest is missing target Python version")
    return f"Python{parts[0]}.{parts[1]}"


def require_runtime_matches(info, manifest):
    expected = expected_runtime(manifest)
    actual = str(info.get("Runtime") or "")
    if actual.lower() != expected.lower():
        raise ReleaseRejected(
            f"Function runtime {actual or '<missing>'} does not match release target {expected}")


def _zip_check(archive):
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            if HANDLER.split(".")[0] + ".py" not in zf.namelist():
                raise ReleaseRejected("Archive is missing index.py SCF entrypoint")
    except zipfile.BadZipFile:
        raise ReleaseRejected("Archive is not a valid ZIP file") from None


def load_release(release_dir, expected_commit):
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit or ""):
        raise ReleaseRejected("Expected commit must be a full 40-hex Git SHA")
    directory = Path(release_dir)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    archive = (directory / "payload.zip").read_bytes()
    digest = sha256_hex(archive)
    if manifest.get("flavor") != "scf" or manifest.get("entrypoint") != HANDLER:
        raise ReleaseRejected("Release manifest is not the Tencent SCF flavor")
    if manifest.get("commit") != expected_commit:
        raise ReleaseRejected("Release manifest commit differs from expected commit")
    box = manifest.get("archive") or {}
    if box.get("sha256") != digest or box.get("size") != len(archive):
        raise ReleaseRejected("payload.zip digest or size differs from release manifest")
    _zip_check(archive)
    return manifest, archive, digest


def smoke_once(base_url, preview, request):
    base = checked_base_url(base_url)
    status, body = request(base + "/healthz")
    if status != 200 or json.loads(body).get("status") != "ok":
        raise ReleaseRejected(f"smoke /healthz failed (status={status})")
    status, body = request(base + "/video/getPublicVideoList?skip=0&limit=1")
    data = json.loads(body)
    if status != 200 or data.get("code") != 0 or not isinstance(data.get("data"), dict):
        raise ReleaseRejected(f"smoke public list failed (status={status})")
    page = data["data"]
    if not isinstance(page.get("list"), list) or type(page.get("total")) is not int:
        raise ReleaseRejected("smoke public list payload shape mismatch")
    result = {"healthz": status, "public_list": status, "preview_gates": False}
    if preview:
        status_hc, body_hc = request(base + "/healthCheck")
        status_post, _ = request(base + "/video/getPublicVideoList", method="POST", body=b"")
        status_other, _ = request(base + "/video/getMyVideoList?skip=0&limit=1")
        status_host, _ = request(base + "/video/getPublicVideoList?skip=0&limit=1",
                                 headers={"X-Forwarded-Host": "oneclick.video"})
        statuses = {"healthCheck": status_hc, "write_post": status_post,
                    "non_whitelist": status_other, "legacy_host": status_host}
        ok = (status_hc == 200 and body_hc.startswith("ok") and status_post == 403
              and status_other == 403 and status_host == 421)
        if not ok:
            raise ReleaseRejected("preview gate smoke failed: " + json.dumps(statuses, sort_keys=True))
        result.update(statuses)
        result["preview_gates"] = True
    return result


def smoke(base_url, *, preview, request=http_request, sleep=time.sleep, attempts=5, interval=3):
    last_error = None
    for attempt in range(attempts):
        try:
            return smoke_once(base_url, preview, request)
        except (ReleaseRejected, ValueError) as error:
            last_error = error
            if attempt + 1 < attempts:
                sleep(interval)
    raise ReleaseRejected(f"Smoke checks failed after {attempts} attempts: {last_error}") from None


def _remote_sha256(functions, download):
    info = functions.address(FUNCTION_NAME)
    blob = download(info["Url"])
    return sha256_hex(blob), info.get("CodeSha256")


def _wait_remote_sha(functions, expected_sha, download, sleep, attempts=10):
    actual = None
    for attempt in range(attempts):
        actual, api_sha = _remote_sha256(functions, download)
        if actual == expected_sha and api_sha in (None, "", expected_sha):
            return actual
        sleep(3)
    raise ReleaseRejected(f"Remote $LATEST ZIP SHA256 mismatch (got {actual}, expected {expected_sha})")


def _push_code(functions, archive, previous_mod_time):
    functions.update_code(FUNCTION_NAME, archive, HANDLER)
    try:
        return functions.wait_active(FUNCTION_NAME, previous_mod_time=previous_mod_time)
    finally:
        cleanup = getattr(functions, "cleanup_staged", None)
        if callable(cleanup):
            cleanup()


def _write_receipt(receipt, receipt_path):
    text = json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if receipt_path:
        Path(receipt_path).write_text(text, encoding="utf-8")
    return receipt


def _preview_from_env(variables):
    return variables.get("BACKEND_READ_ONLY_PREVIEW", "false").strip().lower() == "true"


def deploy(functions, release_dir, expected_commit, *, base_url=DEFAULT_BASE_URL, preview=None,
           backup_dir=None, receipt_path=None, download=download_url, request=http_request,
           sleep=time.sleep):
    checked_base_url(base_url)
    manifest, archive, new_sha = load_release(release_dir, expected_commit)
    before = functions.get(FUNCTION_NAME)
    require_cls_disabled(before)
    require_runtime_matches(before, manifest)
    before_mod, before_env = before["ModTime"], env_dict(before)
    preview_mode = _preview_from_env(before_env) if preview is None else preview

    old_zip = download(functions.address(FUNCTION_NAME)["Url"])
    _zip_check(old_zip)
    old_sha = sha256_hex(old_zip)
    if backup_dir:
        backup_path = Path(backup_dir)
        backup_path.mkdir(parents=True, exist_ok=True)
        (backup_path / f"previous-{old_sha[:12]}.zip").write_bytes(old_zip)
    pre_version = functions.publish_version(
        FUNCTION_NAME, f"pre-deploy {before_mod} sha256={old_sha[:12]}")

    after = _push_code(functions, archive, before_mod)
    try:
        _wait_remote_sha(functions, new_sha, download, sleep)
        smoke_result = smoke(base_url, preview=preview_mode, request=request, sleep=sleep)
        version = functions.publish_version(FUNCTION_NAME, f"git={expected_commit} sha256={new_sha[:12]}")
    except Exception:
        restored = _push_code(functions, old_zip, after["ModTime"])
        _wait_remote_sha(functions, old_sha, download, sleep)
        smoke(base_url, preview=preview_mode, request=request, sleep=sleep)
        rollback_version = functions.publish_version(FUNCTION_NAME, f"auto-rollback sha256={old_sha[:12]}")
        _write_receipt({
            "mode": "deploy", "function": FUNCTION_NAME, "region": REGION,
            "status": "rolled_back", "commit": expected_commit, "sha256": new_sha,
            "restoredSha256": old_sha, "modTime": restored.get("ModTime"),
            "rollbackVersion": rollback_version,
        }, receipt_path)
        raise ReleaseRejected("Deployment verification failed; previous SCF code restored") from None

    require_cls_disabled(functions.get(FUNCTION_NAME))
    receipt = {
        "mode": "deploy", "function": FUNCTION_NAME, "region": REGION, "status": "deployed",
        "commit": manifest["commit"], "sha256": new_sha, "previousSha256": old_sha,
        "modTime": after.get("ModTime"), "previousModTime": before_mod,
        "version": version, "preDeployVersion": pre_version, "preview": preview_mode,
        "environmentKeys": sorted(before_env.keys()), "smoke": smoke_result,
    }
    return _write_receipt(receipt, receipt_path)


def rollback(functions, backup_zip, expected_sha256, *, base_url=DEFAULT_BASE_URL, preview=None,
             receipt_path=None, download=download_url, request=http_request, sleep=time.sleep):
    checked_base_url(base_url)
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or ""):
        raise ReleaseRejected("Rollback requires expected ZIP SHA256 (64 lowercase hex)")
    archive = Path(backup_zip).read_bytes()
    if sha256_hex(archive) != expected_sha256:
        raise ReleaseRejected("Backup ZIP SHA256 mismatch")
    _zip_check(archive)
    before = functions.get(FUNCTION_NAME)
    require_cls_disabled(before)
    current_env = env_dict(before)
    preview_target = _preview_from_env(current_env) if preview is None else preview
    after = _push_code(functions, archive, before["ModTime"])
    _wait_remote_sha(functions, expected_sha256, download, sleep)
    smoke_result = smoke(base_url, preview=preview_target, request=request, sleep=sleep)
    version = functions.publish_version(FUNCTION_NAME, f"rollback sha256={expected_sha256[:12]}")
    require_cls_disabled(functions.get(FUNCTION_NAME))
    receipt = {
        "mode": "rollback", "function": FUNCTION_NAME, "region": REGION, "status": "rolled_back",
        "sha256": expected_sha256, "previousSha256": None, "modTime": after.get("ModTime"),
        "previousModTime": before["ModTime"], "version": version, "smoke": smoke_result,
    }
    return _write_receipt(receipt, receipt_path)


def configure_preview(functions, environ, *, apply=False, base_url=DEFAULT_BASE_URL,
                      receipt_path=None, request=http_request, sleep=time.sleep):
    checked_base_url(base_url)
    uri = (environ.get("V2_PREVIEW_MONGODB_URI") or "").strip()
    database = (environ.get("V2_PREVIEW_MONGODB_DATABASE") or "").strip()
    signing = (environ.get("V2_PREVIEW_COVER_OSS_SIGNING") or "true").strip().lower()
    if (not uri.startswith(("mongodb://", "mongodb+srv://")) or any(c.isspace() for c in uri)):
        raise ReleaseRejected("V2_PREVIEW_MONGODB_URI must be a non-empty mongodb URI")
    if not database or any(c in database for c in " .$/\\\x00\""):
        raise ReleaseRejected("V2_PREVIEW_MONGODB_DATABASE is invalid")
    if signing not in {"true", "false"}:
        raise ReleaseRejected("V2_PREVIEW_COVER_OSS_SIGNING must be true or false")

    before = functions.get(FUNCTION_NAME)
    require_cls_disabled(before)
    current_env = env_dict(before)
    if signing == "true":
        oss_keys = ("OSS_BUCKET", "OSS_ENDPOINT", "OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET")
        if any(not current_env.get(key, "").strip() for key in oss_keys):
            raise ReleaseRejected("Preview OSS signing requires existing OSS configuration on the function")
    merged = {
        **current_env, "BACKEND_READ_ONLY_PREVIEW": "true",
        "V2_PREVIEW_MONGODB_URI": uri, "V2_PREVIEW_MONGODB_DATABASE": database,
        "V2_PREVIEW_COVER_OSS_SIGNING": signing,
    }
    changed = sorted(key for key, value in merged.items() if current_env.get(key) != value)
    if not apply:
        return _write_receipt({
            "mode": "configure-preview", "applied": False, "changedKeys": changed, "ossSigning": signing,
        }, receipt_path)

    timeout, memory = before.get("Timeout", 60), before.get("MemorySize", 1024)
    functions.update_environment(FUNCTION_NAME, merged, timeout=timeout, memory_size=memory)
    try:
        after = functions.wait_active(FUNCTION_NAME, previous_mod_time=before["ModTime"])
        observed = env_dict(functions.get(FUNCTION_NAME))
        if observed.get("BACKEND_READ_ONLY_PREVIEW") != "true" or observed.get("V2_PREVIEW_MONGODB_URI") != uri:
            raise ReleaseRejected("Function preview environment did not converge")
        require_cls_disabled(after)
        smoke_result = smoke(base_url, preview=True, request=request, sleep=sleep)
    except Exception:
        functions.update_environment(FUNCTION_NAME, current_env, timeout=timeout, memory_size=memory)
        functions.wait_active(FUNCTION_NAME, previous_mod_time=before["ModTime"])
        raise ReleaseRejected("Preview configuration failed smoke; previous environment restored") from None

    return _write_receipt({
        "mode": "configure-preview", "applied": True, "changedKeys": changed,
        "modTime": after.get("ModTime"), "ossSigning": signing, "smoke": smoke_result,
    }, receipt_path)


def main(argv=None, *, functions=None, environ=None):
    environ = environ if environ is not None else os.environ
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["deploy", "rollback", "configure-preview"], required=True)
    parser.add_argument("--release-dir")
    parser.add_argument("--expected-commit", default=environ.get("GITHUB_SHA", ""))
    parser.add_argument("--backup-zip")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--backup-dir")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--apply-preview-config", action="store_true")
    parser.add_argument("--preview", choices=["auto", "true", "false"], default="auto")
    parser.add_argument("--receipt")
    args = parser.parse_args(argv)
    try:
        if functions is None:
            secret_id, secret_key = (environ.get("TENCENTCLOUD_SECRET_ID", ""),
                                     environ.get("TENCENTCLOUD_SECRET_KEY", ""))
            client = Tc3Client(secret_id, secret_key, region=REGION)
            cos = CosBucket(STAGING_COS_BUCKET, REGION, secret_id, secret_key)
            functions = ScfFunctions(client, cos_client=cos)
        preview = None if args.preview == "auto" else args.preview == "true"
        if args.mode == "deploy":
            if not args.release_dir:
                raise ReleaseRejected("--release-dir is required for deploy")
            result = deploy(functions, args.release_dir, args.expected_commit,
                            base_url=args.base_url, preview=preview, backup_dir=args.backup_dir,
                            receipt_path=args.receipt, download=download_url, request=http_request)
        elif args.mode == "rollback":
            if not args.backup_zip or not args.expected_sha256:
                raise ReleaseRejected("--backup-zip and --expected-sha256 are required for rollback")
            result = rollback(functions, args.backup_zip, args.expected_sha256,
                              base_url=args.base_url, preview=preview, receipt_path=args.receipt,
                              download=download_url, request=http_request)
        else:
            result = configure_preview(functions, environ, apply=args.apply_preview_config,
                                       base_url=args.base_url, receipt_path=args.receipt,
                                       request=http_request)
    except (ReleaseRejected, ScfApiError) as error:
        parser.exit(1, "SCF release rejected: " + str(error) + "\n")
    except Exception as error:
        # Never echo arbitrary network/OS exception strings that might embed URLs or credentials.
        parser.exit(1, "SCF release rejected: " + type(error).__name__ + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
