"""Opt-in upload assembly with explicitly supplied services."""

import secrets
from datetime import UTC, datetime
from time import time_ns
from urllib.parse import urlencode

from video_serverless.adapters.mongo_file_uploads import MongoUploadFiles
from video_serverless.adapters.mongo_identifiers import MongoIdSequences
from video_serverless.adapters.mongo_local_covers import MongoLocalCovers
from video_serverless.adapters.mongo_video_creation import MongoCreationWrites
from video_serverless.adapters.mongo_video_status import MongoVideoStatus
from video_serverless.business.file_uploads import FileUploads
from video_serverless.business.identifiers import Identifiers
from video_serverless.business.video_creation import VideoCreation
from video_serverless.business.video_status import VideoStatuses
from video_serverless.business.youtube_covers import YoutubeCoverTransfer
from video_serverless.file_upload_application import FileUploadApplication
from video_serverless.upload_application import UploadApplication
from video_serverless.video_status_application import VideoStatusApplication


def build_upload_application(database_provider, cycle, *, local_clock, local_timezone, worker, datacenter,
                             internal_base_url):
    if not internal_base_url:
        raise ValueError("Creation internal base URL must be explicit and nonempty")
    identifiers = build_upload_identifiers(database_provider, local_clock, worker, datacenter)
    creation = VideoCreation(MongoCreationWrites(database_provider), identifiers,
                             lambda: datetime.now(UTC), local_timezone, internal_base_url)
    statuses = VideoStatusApplication(VideoStatuses(MongoVideoStatus(database_provider)), cycle)
    return UploadApplication(creation, cycle, statuses)


def build_file_upload_application(database_provider, cycle, objects):
    return FileUploadApplication(FileUploads(MongoUploadFiles(database_provider), objects), cycle)


def build_upload_identifiers(database_provider, local_clock, worker, datacenter):
    return Identifiers(MongoIdSequences(database_provider, worker, datacenter), local_clock,
                       lambda: time_ns() // 1_000_000, lambda: f"{secrets.randbelow(1000):03d}", worker, datacenter)


def build_youtube_cover_transfer(database_provider, youtube, ids, *, local_timezone,
                                access_base_url, callback_base_url):
    """Compose the cover sender for callers with a Hong Kong client and an authenticated uploader."""
    def callback_url(path, parameters):
        return callback_base_url.rstrip("/") + path + "?" + urlencode(parameters)

    return YoutubeCoverTransfer(MongoLocalCovers(database_provider), youtube, ids, lambda: datetime.now(UTC),
                                local_timezone, access_base_url.rstrip("/") + "/",
                                secrets.token_urlsafe, callback_url)
