"""Environment-driven backend composition for FC HTTP and event invocations."""

import logging
import os
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from threading import Lock
from urllib.parse import quote, urlsplit
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from video_serverless.adapters.cloud_objects import OssCloudObjects
from video_serverless.adapters.cloud_submit import FcHttpClient
from video_serverless.adapters.feishu_watch import configured_notifier
from video_serverless.adapters.mongo import MongoPublicVideoProbe
from video_serverless.adapters.mongo_cloud_task_callback import MongoCloudTaskCallbacks
from video_serverless.adapters.mongo_cloud_tasks import MongoCloudMedia, MongoCloudTaskInbox
from video_serverless.adapters.mongo_ip_cache import ReadOnlyLocations
from video_serverless.adapters.mongo_local_covers import MongoLocalCovers
from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore
from video_serverless.adapters.mongo_raw_file_completion import MongoRawFileCompletion
from video_serverless.adapters.mongo_task_inbox import MongoRawDelivery, MongoTaskInbox
from video_serverless.adapters.oss_output_registration import OssOutputRegistration
from video_serverless.adapters.oss_raw_objects import OssRawObjects
from video_serverless.backend_application import BackendApplication
from video_serverless.backend_bootstrap import build_backend_application, build_public_videos
from video_serverless.business.cloud_task_callback import CloudTaskCallback
from video_serverless.business.cloud_task_submission import CPU, GPU, CloudTaskSubmission
from video_serverless.business.raw_file_completion import RawFileCompletion
from video_serverless.business.task_recovery import RawTaskQueue
from video_serverless.business.youtube_covers import YoutubeCoverCompletion
from video_serverless.cloud_task_callback_application import CALLBACK_PATH, CloudTaskCallbackApplication
from video_serverless.local_output_bootstrap import build_local_scan_application
from video_serverless.local_scan_application import LocalScanApplication
from video_serverless.public_video_application import PreviewApplication
from video_serverless.recovery_application import RecoveryApplication
from video_serverless.upload_bootstrap import build_upload_identifiers


def _bucket(config):
    from video_serverless.adapters.s3_storage import S3Bucket

    return S3Bucket(config["OSS_BUCKET"], endpoint=config.get("S3_ENDPOINT") or config["OSS_ENDPOINT"],
                    region=config.get("S3_REGION", "cn-beijing"),
                    access_key_id=config["OSS_ACCESS_KEY_ID"], secret_key=config["OSS_ACCESS_KEY_SECRET"])


def _avatar_objects(environ):
    role_arn = (environ.get("AVATAR_ROLE_ARN") or "").strip()
    if not role_arn:
        return None
    from video_serverless.adapters.oss_avatars import OssAvatars

    return OssAvatars(bucket=environ["OSS_BUCKET"], endpoint=environ["OSS_ENDPOINT"],
                      access_key_id=environ["OSS_ACCESS_KEY_ID"],
                      secret_key=environ["OSS_ACCESS_KEY_SECRET"], role_arn=role_arn)


class SignedUrls:
    def __init__(self, bucket):
        self.bucket = bucket

    def sign(self, key, validity_seconds):
        # Presigned URLs keep literal slashes in object keys so OSS finds the object.
        url = self.bucket.sign_url("GET", key, validity_seconds, slash_safe=True)
        return "https://" + url[len("http://"):] if url.startswith("http://") else url


def _playlist(url):
    try:
        with urlopen(url, timeout=10) as response:
            return response.read().decode("utf-8")
    except OSError:
        raise RuntimeError("Signed playlist read failed") from None


@dataclass(frozen=True)
class BackendRuntime:
    application: BackendApplication | PreviewApplication
    raw: RecoveryApplication | None
    submissions: CloudTaskSubmission | None
    local_scan: LocalScanApplication | None
    delivery: MongoRawDelivery | None
    base_url: str

    def recover(self, limit=100):
        if self.raw is None:
            raise ValueError("Video tasks disabled")
        if type(limit) is not int or limit < 1:
            raise ValueError("Positive integer scan limit required")
        counts = {}
        errors = []
        scans = [("cloudScanned", self.submissions.recover),
                 ("callbacksScanned", self.application.cloud_callback.callbacks.recover)]
        scan_limit = limit
        if self.application.task_events is None:
            scans[:0] = [("rawRecovered", self.raw.recover), ("rawConsumed", self.consume_pending)]
        else:
            scan_limit = None
            try:
                results = self.application.handle_event({"action": "recover", "limit": limit})
                counts.update(rawRecovered=results["recovered"], rawConsumed=results["processed"])
            except Exception as error:
                errors.append(error)
        for name, recover in scans:
            try:
                counts[name] = recover(scan_limit)
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("Backend recovery failed", errors)
        return counts

    def consume_pending(self, limit):
        if self.delivery is None:
            raise ValueError("Video tasks disabled")
        count = 0
        for row in self.delivery.pending(self.raw.queue.clock(), limit):
            count += bool(self.raw.consume(row["_id"], row["attemptId"], row["deliveryCount"]))
        return count


_FLAGS = ("public_comment_reads", "comment_writes", "video_reactions", "subscription_reads",
          "subscription_writes", "notification_reads", "notification_writes", "task_events", "task_deadlines",
          "openapi_rate_limit", "openapi_docs", "paid_task_guard", "cloud_task_timeout_retry", "oauth_exchange",
          "youtube_raw_handoff", "watch_log", "feishu_watch_notify", "video_detail")


def _playback_env(environ):
    secret = (environ.get("PLAYBACK_SIGNATURE_SECRET") or "").strip()
    base = (environ.get("INTERNAL_BASE_URL") or "").strip()
    if bool(secret) != bool(base):
        raise ValueError("PLAYBACK_SIGNATURE_SECRET and INTERNAL_BASE_URL must be configured together")
    if secret:
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.fragment or parsed.query):
            raise ValueError("Expected HTTPS URL without credentials, fragment or query for INTERNAL_BASE_URL")
    return secret, base


def preview_enabled(environ, *, default="true"):
    value = environ.get("BACKEND_READ_ONLY_PREVIEW", default).lower()
    if value not in {"true", "false"}:
        raise ValueError("Expected true or false for BACKEND_READ_ONLY_PREVIEW")
    return value == "true"


@dataclass(frozen=True)
class PublicCoverUrls:
    origin: str

    def sign(self, key, validity_seconds):
        if not key or any(part in {".", ".."} for part in key.split("/")):
            raise ValueError("Invalid cover key")
        return self.origin + "/" + quote(key, safe="/")


def _validate_preview_uri(uri):
    scheme, separator, rest = uri.partition("://")
    if (not separator or scheme not in {"mongodb", "mongodb+srv"}
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in uri)):
        raise ValueError("Invalid preview MongoDB URI")
    # Inspect only the seed list, leaving credentials and options untouched.
    authority = rest.partition("/")[0].partition("?")[0].partition("#")[0]
    for seed in authority.rpartition("@")[2].split(","):
        host = seed[1:].partition("]")[0] if seed.startswith("[") else seed.partition(":")[0]
        if not host.strip():
            raise ValueError("Invalid preview MongoDB URI")


def _validate_preview_origin(origin):
    if any(c.isspace() or ord(c) < 32 or c in "\x7f?#" for c in origin):
        raise ValueError("Invalid preview cover origin")
    try:
        parsed = urlsplit(origin)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid preview cover origin") from None
    if (port == 0 or parsed.netloc.endswith(":")
            or parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or parsed.hostname.rstrip(".") in {"oneclick.video", "www.oneclick.video"}):
        raise ValueError("Invalid preview cover origin")


def _preview_cover_urls(environ):
    flag = environ.get("V2_PREVIEW_COVER_OSS_SIGNING", "false").lower()
    if flag not in {"true", "false"}:
        raise ValueError("Expected true or false for V2_PREVIEW_COVER_OSS_SIGNING")
    if flag == "true":
        oss_keys = ("OSS_BUCKET", "OSS_ENDPOINT", "OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET")
        missing = [key for key in oss_keys if not environ.get(key, "").strip()]
        if missing:
            raise ValueError("Missing preview OSS signing configuration: " + ", ".join(missing))
        return SignedUrls(_bucket(environ))
    if not environ.get("V2_PREVIEW_COVER_BASE_URL", "").strip():
        raise ValueError("Missing preview configuration: V2_PREVIEW_COVER_BASE_URL")
    origin = environ["V2_PREVIEW_COVER_BASE_URL"]
    _validate_preview_origin(origin)
    return PublicCoverUrls(origin.rstrip("/"))


def _preview_runtime(environ):
    mongo_keys = ("V2_PREVIEW_MONGODB_URI", "V2_PREVIEW_MONGODB_DATABASE")
    missing = [key for key in mongo_keys if not environ.get(key, "").strip()]
    if missing:
        raise ValueError("Missing preview configuration: " + ", ".join(missing))
    uri, database = (environ[key] for key in mongo_keys)
    _validate_preview_uri(uri)
    # PyMongo permits the special authentication database despite the dollar sign.
    if database != "$external" and any(c in database for c in ' .$/\\\x00"'):
        raise ValueError("Invalid preview MongoDB database")
    urls = _preview_cover_urls(environ)
    zone = ZoneInfo(environ.get("BACKEND_TIMEZONE", "Asia/Shanghai"))
    db = MongoPublicVideoProbe(uri, database).database
    videos = build_public_videos(db, urls, zone, preview=True)
    return BackendRuntime(PreviewApplication(videos), None, None, None, None, "")


def build_from_env(environ, *, paid_task_lookup=None):
    return _build_runtime(environ, paid_task_lookup=paid_task_lookup, on_ready=None)


def _build_runtime(environ, *, on_ready, paid_task_lookup=None, atomic_watch=False):
    if on_ready is not None and not callable(on_ready):
        raise ValueError("Expected a callable video ready handler")
    if preview_enabled(environ):
        if on_ready is not None:
            raise ValueError("Preview cannot run video tasks")
        return _preview_runtime(environ)
    required = ("MONGODB_URI", "MONGODB_DATABASE", "OSS_BUCKET", "OSS_ENDPOINT", "OSS_ACCESS_KEY_ID",
                "OSS_ACCESS_KEY_SECRET", "CALLBACK_SECRET", "PUBLIC_BASE_URL", "COVER_ACCESS_BASE_URL",
                "TRANSCODE_CPU_URL", "TRANSCODE_GPU_URL", "TRANSCODE_INVOKE_SECRET")
    missing = [key for key in required if not environ.get(key, "").strip()]
    if missing:
        raise ValueError("Missing backend configuration: " + ", ".join(missing))
    for key in ("PUBLIC_BASE_URL", "COVER_ACCESS_BASE_URL", "TRANSCODE_CPU_URL", "TRANSCODE_GPU_URL"):
        parsed = urlsplit(environ[key])
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.fragment or parsed.query):
            raise ValueError("Expected HTTPS URL without credentials, fragment or query for " + key)
    for key in ("PUBLIC_BASE_URL", "INTERNAL_BASE_URL", "COVER_ACCESS_BASE_URL"):
        host = urlsplit(environ.get(key, "")).hostname or ""
        if host.rstrip(".") in {"oneclick.video", "www.oneclick.video"}:
            raise ValueError("Legacy site is not a backend target: " + key)
    flags = {}
    for flag in _FLAGS:
        key = "ENABLE_" + flag.upper()
        value = environ.get(key, "false").lower()
        if value not in ("true", "false"):
            raise ValueError("Expected true or false for " + key)
        flags[flag] = value == "true"
    task_flags = ("task_events", "task_deadlines", "paid_task_guard", "cloud_task_timeout_retry",
                  "youtube_raw_handoff")
    if on_ready is None and (environ.get("ENABLE_VIDEO_READY", "false").lower() != "false"
                             or any(flags[key] for key in task_flags)):
        raise ValueError("Video tasks require isolated ownership, IA storage and durable ready delivery")
    zone = ZoneInfo(environ.get("BACKEND_TIMEZONE", "Asia/Shanghai"))

    def clock():
        return datetime.now(UTC)

    def local_clock():
        return datetime.now(zone)

    db = MongoPublicVideoProbe(environ["MONGODB_URI"], environ["MONGODB_DATABASE"]).database
    bucket = _bucket(environ)
    avatar_objects = _avatar_objects(environ)
    base = environ["PUBLIC_BASE_URL"].rstrip("/")
    playback_secret, internal_base = _playback_env(environ)
    file_redirects = None
    if playback_secret:
        from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
        from video_serverless.adapters.mongo_file_redirects import MongoFileRedirectKeys
        from video_serverless.business.file_access import FileRedirects

        def playback_clock_ms():
            return int(datetime.now(UTC).timestamp() * 1000)

        file_redirects = FileRedirects(
            keys=MongoFileRedirectKeys(db), urls=SignedUrls(bucket),
            signatures=HmacAccessSignatures(playback_secret, playback_clock_ms),
        )
    worker = int(environ.get("SNOWFLAKE_WORKER", "0"))
    datacenter = int(environ.get("SNOWFLAKE_DATACENTER", "0"))
    if not (0 <= worker <= 31 and 0 <= datacenter <= 31):
        raise ValueError("Snowflake worker and datacenter must be between 0 and 31")
    if on_ready is None:
        # Keep the independent cover callback without constructing shared task stores.
        objects = OssOutputRegistration(bucket, _playlist, logging.getLogger(__name__).warning)
        covers = YoutubeCoverCompletion(MongoLocalCovers(db), objects, clock)
        callback = CloudTaskCallbackApplication(None, secret=environ["CALLBACK_SECRET"], youtube_covers=covers)
        queue = raw_worker = None
        flags.pop("youtube_raw_handoff")
    else:
        ids = build_upload_identifiers(db, local_clock, worker, datacenter)
        scan = build_local_scan_application(db, bucket, _playlist, ids, clock, on_ready)
        objects = OssCloudObjects(bucket)
        media = MongoCloudMedia(database_provider=db, ids=ids, clock=clock, timezone=zone,
                                access_base_url=environ["COVER_ACCESS_BASE_URL"].rstrip("/") + "/",
                                registration=scan.registration)
        client = FcHttpClient(
            {CPU: environ["TRANSCODE_CPU_URL"], GPU: environ["TRANSCODE_GPU_URL"]}, environ["TRANSCODE_INVOKE_SECRET"])
        submissions = CloudTaskSubmission(MongoCloudTaskInbox(db), media, client, objects, clock, on_ready,
                                          environ["OSS_BUCKET"], environ["OSS_ENDPOINT"], base + CALLBACK_PATH,
                                          secrets.token_hex, lambda: secrets.randbelow(10000))
        legacy_callbacks = CloudTaskCallback(
            MongoCloudTaskCallbacks(db()), scan.registration.objects, objects.manifest, ids, clock,
            logging.getLogger(__name__).info, on_ready)
        callback = CloudTaskCallbackApplication(legacy_callbacks, submissions, environ["CALLBACK_SECRET"])
        inbox = MongoTaskInbox(db)
        delivery = MongoRawDelivery(inbox)
        queue = RawTaskQueue(inbox, delivery, clock)
        raw_worker = RawFileCompletion(store=MongoRawFileCompletion(db), objects=OssRawObjects(bucket),
                                       tasks=submissions, clock=clock,
                                       youtube_raw_handoff=flags.pop("youtube_raw_handoff"))
    rate_limits = MongoRateLimitStore(database_provider=db) if flags.pop("openapi_rate_limit") else None
    watch_enabled = flags.pop("watch_log")
    notify_enabled = flags.pop("feishu_watch_notify")
    notifier = configured_notifier(environ, base) if watch_enabled and notify_enabled else None
    app = build_backend_application(db, SignedUrls(bucket), profile="prod", local_clock=local_clock,
                                    display_timezone=zone, worker=worker, datacenter=datacenter,
                                    avatar_objects=avatar_objects,
                                    ip_locations=ReadOnlyLocations(db) if watch_enabled else None,
                                    watch_notify=notifier, fc_watch=watch_enabled, atomic_watch=atomic_watch,
                                    playback_signature_secret=playback_secret or None,
                                    internal_base_url=internal_base or None, file_redirects=file_redirects,
                                    raw_completion_queue=queue, cloud_callback=callback,
                                    task_event_worker=raw_worker, rate_limits=rate_limits,
                                    paid_task_lookup=paid_task_lookup, video_detail=flags.pop("video_detail"),
                                    **flags)
    if on_ready is None:
        return BackendRuntime(app, None, None, None, None, base)
    submissions = app.cloud_callback.submissions
    raw = RecoveryApplication(queue=app.raw_completion.requests.queue,
                              worker=replace(raw_worker, tasks=submissions))
    return BackendRuntime(app, raw, submissions, scan, delivery, base)


_runtime = None
_lock = Lock()


def get_runtime():
    return _cached_runtime(preview_default="true")


def get_legacy_runtime():
    return _cached_runtime(preview_default="false")


def get_scf_runtime():
    return _cached_runtime(preview_default="false", scf=True)


def _cached_runtime(*, preview_default, scf=False):
    global _runtime
    flag = "BACKEND_READ_ONLY_PREVIEW"
    value = os.environ.get(flag, preview_default)
    atomic = scf and value.lower() == "false" and os.environ.get(
        "ENABLE_SCF_WATCH_TRANSACTION", "false").lower() == "true"
    key = (preview_default, value, atomic)
    with _lock:
        if _runtime is None:
            _runtime = {}
        if key not in _runtime:
            env = dict(os.environ)
            env[flag] = value
            _runtime[key] = (_build_runtime(env, on_ready=None, atomic_watch=True) if atomic else build_from_env(env))
        return _runtime[key]
