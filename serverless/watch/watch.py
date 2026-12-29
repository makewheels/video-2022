"""Tencent SCF entry for the standalone single-video watch page (/watch/).

The page and player assets are served from ``watchassets/`` and the playback,
playlist and file-access routes reuse the shared backend application. Runtime
settings (database user, OSS credentials, signing secret, object prefix and the
one allowed watch/video pair) come from the ``WATCH_CFG`` JSON environment
variable; no credentials are stored in the repository.
"""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from pymongo import MongoClient

from video_serverless import backend_scf
from video_serverless.adapters.hmac_access_signatures import HmacAccessSignatures
from video_serverless.adapters.mongo_file_redirects import MongoFileRedirectKeys
from video_serverless.adapters.s3_storage import S3Bucket
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.backend_runtime import SignedUrls
from video_serverless.business.file_access import FileRedirects

cfg = json.loads(os.environ["WATCH_CFG"])
name = cfg["db"]
db = MongoClient(
    "101.42.140.207", username=name, password=cfg["pw"], authSource=name, tz_aware=True,
    serverSelectionTimeoutMS=4000, socketTimeoutMS=5000,
)[name]
base = "https://serverless.oneclick.video/watch"
bucket = S3Bucket(
    cfg.get("bucket", "video-2022-dev"), endpoint=cfg.get("endpoint", "s3.oss-cn-beijing.aliyuncs.com"),
    region=cfg.get("region", "cn-beijing"), access_key_id=cfg["id"], secret_key=cfg["secret"])


class Scoped(SignedUrls):
    def sign(self, key, validity_seconds):
        if not key.startswith(cfg["prefix"]) or ".." in key:
            raise ValueError()
        return super().sign(key, validity_seconds)


urls = Scoped(bucket)


def provider():
    return db


redirs = FileRedirects(
    MongoFileRedirectKeys(provider), urls, HmacAccessSignatures(cfg["signature"], lambda: int(time.time() * 1000)))
app = build_backend_application(
    provider, urls, profile="prod", local_clock=lambda: datetime.now(UTC), display_timezone=UTC,
    worker=1, datacenter=1, playback_signature_secret=cfg["signature"], internal_base_url=base,
    file_redirects=redirs)
backend_scf.get_runtime = lambda: SimpleNamespace(application=app)
root = Path(__file__).parent / "watchassets"


def reply(body, mime, status=200, headers=None):
    return dict(
        statusCode=status, isBase64Encoded=False,
        headers={"Content-Type": mime, "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
                 "Cache-Control": "no-store", **(headers or {})},
        body=body)


def main(event, ctx):
    path = event.get("path", "")
    if not path.startswith("/watch/") or event.get("httpMethod") != "GET":
        return reply("Not found", "text/plain", 404)
    path = path[6:]
    query = dict(backend_scf._parameters(event))
    if path == "/" and query.get("v") == cfg["watch"]:
        return reply((root / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")
    if path in ("/player.js", "/player.css"):
        return reply(
            (root / path[1:]).read_text(encoding="utf-8"),
            "application/javascript" if path.endswith("js") else "text/css",
            headers={"Cache-Control": "public,max-age=3600"})
    if path == "/poster":
        return reply("", "text/plain", 302, {"Location": urls.sign(cfg["prefix"] + "poster.jpg", 1800)})
    if path in ("/watchController/getWatchInfo", "/watchController/getMultivariantPlaylist.m3u8",
                "/watchController/getM3u8Content.m3u8", "/file/access"):
        if path.endswith("getWatchInfo"):
            if query.get("watchId") != cfg["watch"]:
                return reply("Not found", "text/plain", 404)
        elif query.get("videoId") != cfg["vid"]:
            return reply("Not found", "text/plain", 404)
        result = backend_scf.main_handler(
            dict(event, path=path, headers={"Host": "serverless.oneclick.video", "Accept": "*/*"},
                 body="", isBase64Encoded=False), ctx)
        if path.endswith(".m3u8"):
            result["headers"]["Content-Type"] = "application/vnd.apple.mpegurl"
        return result
    return reply("Not found", "text/plain", 404)
