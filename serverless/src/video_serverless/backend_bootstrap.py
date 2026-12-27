"""Explicit isolated backend assembly; production environment and entrypoints stay separate."""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from video_serverless.adapters.mongo_app_versions import MongoAppVersions
from video_serverless.adapters.mongo_bill_reads import MongoBillReads
from video_serverless.adapters.mongo_comment_reads import MongoCommentReads
from video_serverless.adapters.mongo_comment_writes import MongoCommentWrites
from video_serverless.adapters.mongo_cover_urls import MongoCoverUrls
from video_serverless.adapters.mongo_exception_journal import MongoExceptionJournal
from video_serverless.adapters.mongo_local_covers import MongoLocalCovers
from video_serverless.adapters.mongo_local_transcodes import MongoLocalTranscodes
from video_serverless.adapters.mongo_notifications import MongoNotifications
from video_serverless.adapters.mongo_oauth import MongoOAuthAccess
from video_serverless.adapters.mongo_openapi_webhooks import MongoOpenAPIWebhooks
from video_serverless.adapters.mongo_oss_access_batches import MongoOssAccessBatches
from video_serverless.adapters.mongo_playlists import MongoPlaylists
from video_serverless.adapters.mongo_public_videos import MongoPublicVideos
from video_serverless.adapters.mongo_rate_limit import MongoRateLimitStore
from video_serverless.adapters.mongo_raw_file_completion import MongoRawFileCompletion
from video_serverless.adapters.mongo_share_links import MongoShareLinks
from video_serverless.adapters.mongo_subscription_reads import MongoSubscriptionReads
from video_serverless.adapters.mongo_subscription_writes import MongoSubscriptionWrites
from video_serverless.adapters.mongo_traffic_statistics import MongoTrafficReads
from video_serverless.adapters.mongo_users import MongoUserReads
from video_serverless.adapters.mongo_video_admin import MongoVideoAdmin
from video_serverless.adapters.mongo_video_deletion import MongoVideoDeletion
from video_serverless.adapters.mongo_video_reactions import MongoVideoReactions
from video_serverless.adapters.mongo_video_search import MongoVideoSearch
from video_serverless.adapters.mongo_video_status import MongoVideoStatus
from video_serverless.adapters.oss_access_logs import OssAccessLogs
from video_serverless.adapters.oss_video_deletion import OssVideoDeletion
from video_serverless.app_version_application import METHODS as APP_VERSION_METHODS
from video_serverless.app_version_application import AppVersionApplication
from video_serverless.backend_application import BackendApplication
from video_serverless.bill_application import BILL_METHODS, BillApplication
from video_serverless.business.app_versions import AppVersions
from video_serverless.business.bill_reads import Bills
from video_serverless.business.comment_reads import Comments
from video_serverless.business.comment_writes import CommentWrites
from video_serverless.business.local_covers import LocalCovers
from video_serverless.business.local_transcodes import LocalTranscodes
from video_serverless.business.notifications import Notifications
from video_serverless.business.oauth import OAuthAccess
from video_serverless.business.object_metadata import VideoObjectMetadata
from video_serverless.business.openapi_users import OpenAPIUsers
from video_serverless.business.openapi_webhooks import OpenAPIWebhooks
from video_serverless.business.oss_access_backfill import OssAccessBackfill
from video_serverless.business.oss_access_batches import OssAccessBatches
from video_serverless.business.oss_daily_collection import OssDailyCollection
from video_serverless.business.public_videos import PublicVideos
from video_serverless.business.raw_file_completion import RawCompletionRequests
from video_serverless.business.share_links import ShareLinks
from video_serverless.business.subscription_reads import Subscriptions
from video_serverless.business.subscription_writes import SubscriptionWrites
from video_serverless.business.traffic_statistics import TrafficStatistics
from video_serverless.business.video_admin import VideoAdmin
from video_serverless.business.video_deletion import VideoDeletion
from video_serverless.business.video_reactions import VideoReactions
from video_serverless.business.video_search import VideoSearch
from video_serverless.business.video_status import VideoStatusError
from video_serverless.business.youtube_covers import YOUTUBE_COVER_CALLBACK_PATH, YoutubeCoverCompletion
from video_serverless.cloud_task_callback_application import CALLBACK_PATH
from video_serverless.comment_application import COMMENT_READ_METHODS, CommentReadApplication
from video_serverless.comment_write_application import COMMENT_WRITE_METHODS, CommentWriteApplication
from video_serverless.exception_log_application import METHODS as EXCEPTION_LOG_METHODS
from video_serverless.exception_log_application import ExceptionLogApplication
from video_serverless.file_access_application import FILE_ACCESS_PATH, FileAccessApplication
from video_serverless.file_upload_application import FILE_UPLOAD_ROUTES
from video_serverless.local_cover_application import LOCAL_COVER_METHODS, LocalCoverApplication
from video_serverless.local_transcode_application import LocalTranscodeApplication
from video_serverless.notification_application import NotificationApplication
from video_serverless.oauth_routes import OAuthRoutes
from video_serverless.object_metadata_application import ObjectMetadataApplication
from video_serverless.openapi_doc_routes import OpenAPIDocRoutes
from video_serverless.openapi_user_application import OpenAPIUserApplication
from video_serverless.openapi_webhook_routes import OpenAPIWebhookRoutes
from video_serverless.oss_access_backfill_routes import OssAccessBackfillRoutes
from video_serverless.playlist_crud_application import METHODS as PLAYLIST_METHODS
from video_serverless.playlist_crud_application import PROTECTED as PLAYLIST_PROTECTED
from video_serverless.playlist_crud_application import PlaylistCrudApplication
from video_serverless.ports.file_access import FileRedirectUrls
from video_serverless.ports.rate_limit import RateLimitStore
from video_serverless.public_video_application import MY_VIDEOS, PublicVideoApplication
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH, RawCompletionApplication
from video_serverless.routing_application import RoutingApplication
from video_serverless.search_application import SearchApplication
from video_serverless.share_application import CREATE, STATS, ShareApplication
from video_serverless.subscription_application import SUBSCRIPTION_READ_METHODS, SubscriptionReadApplication
from video_serverless.subscription_write_application import SUBSCRIPTION_WRITE_METHODS, SubscriptionWriteApplication
from video_serverless.traffic_statistics_application import STATISTICS_METHODS, TrafficStatisticsApplication
from video_serverless.upload_bootstrap import (
    build_file_upload_application,
    build_upload_application,
    build_upload_identifiers,
)
from video_serverless.user_application import _AVATAR_PATHS, _METHODS, _PROTECTED
from video_serverless.user_bootstrap import build_user_application
from video_serverless.video_admin_application import DELETE, INFO, RAW_DOWNLOAD, SETTINGS, VideoAdminApplication
from video_serverless.video_admin_application import METHODS as ADMIN_METHODS
from video_serverless.video_reaction_application import (
    VIDEO_REACTION_METHODS,
    VIDEO_REACTION_PROTECTED,
    VideoReactionApplication,
)
from video_serverless.viewing_bootstrap import build_viewing_application
from video_serverless.watch_bootstrap import build_watch_application


def build_public_videos(database_provider, urls, display_timezone, *, preview=False):
    def display_date(value):
        return None if value is None else value.astimezone(display_timezone).strftime("%Y-%m-%d %H:%M:%S")

    covers = MongoCoverUrls(database_provider, urls, preview=preview)
    videos = MongoPublicVideos(database_provider, lambda: datetime.now(UTC), preview=preview)
    return PublicVideos(videos, covers, MongoUserReads(database_provider, preview=preview), display_date)


def build_backend_application(database_provider, urls, *, profile, local_clock, display_timezone,
                              worker, datacenter, avatar_objects=None,
                              playback_signature_secret=None, internal_base_url=None, ip_locations=None,
                              watch_notify=None, fc_watch=False, atomic_watch=False,
                              creation_base_url=None, upload_objects=None, local_cover_access_base_url=None,
                              local_transcode_registration=False, local_transcode_finish=None,
                              public_comment_reads=False, comment_writes=False,
                              video_reactions=False, subscription_reads=False, subscription_writes=False,
                              notification_reads=False, notification_writes=False, raw_completion_queue=None,
                              cloud_callback=None, share_links=False, playlist_crud=False,
                              traffic_statistics=False, video_admin=False, video_detail=False, my_videos=False,
                              openapi_video_create=False,
                              openapi_video_patch=False, openapi_video_delete=False, object_metadata=None,
                              raw_download_urls: FileRedirectUrls | None = None,
                              file_redirects=None, file_access_events=None, app_version_admin_key=None,
                              openapi_webhooks=False, task_events=False, task_event_worker=None,
                              oss_access_batches=False, oss_access_log_bucket=None,
                              oss_access_log_prefix=None, oss_access_log_consumer=None, oss_access_log_lag_days=2,
                              oss_access_log_page_size=1000, oss_access_log_max_attempts=3, task_deadlines=False,
                              paid_task_guard=False, paid_task_lookup=None, cloud_task_timeout_retry=False,
                              paid_task_check_interval=timedelta(seconds=30), paid_task_max_checks=2,
                              access_fee_outbox=False,
                              oss_access_backfill=False, oss_access_backfill_max_days=31,
                              oss_access_daily=False, oss_inventory_daily=False,
                              oss_inventory_bucket=None, oss_inventory_prefix=None,
                              rate_limits: RateLimitStore | None = None, openapi_docs=False, oauth_exchange=False):
    if paid_task_guard or cloud_task_timeout_retry:
        from video_serverless.adapters.mongo_paid_task_guard import build_paid_task_store
        from video_serverless.business.paid_task_guard import PaidTaskGuard
        from video_serverless.business.raw_file_completion import RawFileCompletion

        if cloud_callback is None or cloud_callback.submissions is None:
            raise ValueError("Paid task guard requires cloud task submissions")
        original = cloud_callback.submissions
        store = build_paid_task_store(database_provider, original.inbox)
        guard = PaidTaskGuard(store=store, clock=original.clock, lookup=paid_task_lookup,
                              check_interval=paid_task_check_interval, max_checks=paid_task_max_checks)
        submissions = replace(original, inbox=store, guard=guard,
                              retry_accepted_timeouts=cloud_task_timeout_retry)
        cloud_callback = replace(cloud_callback, submissions=submissions)
        if isinstance(task_event_worker, RawFileCompletion) and task_event_worker.tasks is original:
            task_event_worker = replace(task_event_worker, tasks=submissions)
    deadlines = None
    if task_deadlines:
        from video_serverless.adapters.mongo_task_deadlines import build_task_deadline_store
        from video_serverless.business.task_deadlines import TaskDeadlines

        inbox = None if raw_completion_queue is None else raw_completion_queue.inbox
        clock = local_clock if raw_completion_queue is None else raw_completion_queue.clock
        deadlines = TaskDeadlines(build_task_deadline_store(database_provider, inbox), clock, lambda: uuid4().hex)
        if raw_completion_queue is not None:
            raw_completion_queue = replace(raw_completion_queue, deadlines=deadlines)
    events = None
    if task_events:
        if raw_completion_queue is None or task_event_worker is None:
            raise ValueError("Task events require the raw completion queue and worker")
        from video_serverless.adapters.fc_task_events import build_task_events

        events = build_task_events(raw_completion_queue, task_event_worker)
    log_batches = None
    backfill = None
    if oss_access_batches or oss_access_backfill or oss_access_daily:
        if oss_access_log_bucket is None or not oss_access_log_prefix or not callable(oss_access_log_consumer):
            raise ValueError("OSS access batches require an explicit log bucket, prefix and row consumer")
        log_objects = OssAccessLogs(bucket=oss_access_log_bucket)
        log_batches = OssAccessBatches(
            lister=log_objects, parser=log_objects,
            progress=MongoOssAccessBatches(
                database_provider=database_provider, bucket_name=oss_access_log_bucket.bucket_name,
                log_prefix=oss_access_log_prefix,
            ),
            consume=oss_access_log_consumer, log_prefix=oss_access_log_prefix, clock=local_clock,
            new_batch_id=lambda: uuid4().hex, lag_days=oss_access_log_lag_days, page_size=oss_access_log_page_size,
            max_attempts=oss_access_log_max_attempts,
        )
        if oss_access_backfill:
            backfill = OssAccessBackfill(collector=log_batches, max_days=oss_access_backfill_max_days)
    inventory_daily = None
    if oss_inventory_daily:
        from video_serverless.adapters.oss_inventory import OssInventoryReader
        from video_serverless.adapters.oss_inventory_batches import OssInventoryBatches

        if oss_inventory_bucket is None or not oss_inventory_prefix or not oss_inventory_prefix.rstrip("/"):
            raise ValueError("OSS inventory requires an explicit bucket and prefix")
        inventory = OssInventoryBatches(
            objects=OssAccessLogs(bucket=oss_inventory_bucket),
            reader=OssInventoryReader(bucket=oss_inventory_bucket, clock=local_clock, zone=display_timezone),
            database_provider=database_provider, prefix=oss_inventory_prefix, zone=display_timezone,
        )
        inventory_batches = OssAccessBatches(
            lister=inventory, parser=inventory, consume=inventory.consume,
            progress=MongoOssAccessBatches(
                database_provider=database_provider, bucket_name=oss_inventory_bucket.bucket_name,
                log_prefix=oss_inventory_prefix, collection_name="ossInventoryBatch",
            ),
            log_prefix=oss_inventory_prefix, day_prefix=inventory.day_prefix, clock=local_clock,
            new_batch_id=lambda: uuid4().hex,
        )
        inventory_daily = OssDailyCollection(collector=inventory_batches, zone=display_timezone, lag_days=0)
    access_daily = (
        OssDailyCollection(collector=log_batches, zone=display_timezone, lag_days=2) if oss_access_daily else None
    )
    if file_access_events is not None and file_redirects is None:
        raise ValueError("File access events require file redirects")
    access_fees = None
    if access_fee_outbox:
        from video_serverless.adapters.mongo_access_fee_outbox import MongoAccessFeeOutbox
        from video_serverless.business.access_fee_outbox import AccessFeeOutbox

        if file_redirects is None or file_access_events is not None:
            raise ValueError("Access fee outbox requires file redirects and exclusive access accounting")
        access_fees = AccessFeeOutbox(MongoAccessFeeOutbox(database_provider), local_clock, display_timezone)
    if local_transcode_registration and upload_objects is None:
        raise ValueError("Local transcode registration requires explicit object credentials")
    if local_cover_access_base_url is not None and (not local_cover_access_base_url or upload_objects is None):
        raise ValueError("Local cover registration requires explicit objects and access base URL")
    if (playback_signature_secret is None) != (internal_base_url is None):
        raise ValueError("Playback signature secret and internal base URL must be configured together")
    if playback_signature_secret is not None and (not playback_signature_secret or not internal_base_url):
        raise ValueError("Playback configuration must not be empty")
    users = build_user_application(database_provider, urls, profile=profile, local_clock=local_clock,
                                   worker=worker, datacenter=datacenter, avatar_objects=avatar_objects)

    videos = build_public_videos(database_provider, urls, display_timezone)
    covers = videos.covers
    display_date = videos.display_date
    search = VideoSearch(MongoVideoSearch(database_provider, lambda: datetime.now(UTC)), videos)
    watch = None if playback_signature_secret is None else build_watch_application(
        database_provider, urls, users.cycle, signature_secret=playback_signature_secret,
        internal_base_url=internal_base_url,
    )
    viewing = build_viewing_application(database_provider, urls, users.cycle, ip_locations=ip_locations,
                                        notify=watch_notify, fc_watch=fc_watch, atomic_watch=atomic_watch)
    methods = {**_METHODS, "/video/getPublicVideoList": "GET", "/search": "GET", "/category/list": "GET",
               "/progress/getProgress": "GET", "/watchHistory/getMyHistory": "GET", "/watchHistory/clear": "DELETE",
               "/heartbeat/add": None, "/playback/start": "POST", "/playback/heartbeat": "POST",
               "/playback/exit": "POST"}
    if users.avatars is None:
        for path in _AVATAR_PATHS:
            methods.pop(path)
    if viewing.watch_logs is not None:
        methods["/watchController/addWatchLog"] = "GET"
    if watch is not None:
        methods.update(dict.fromkeys(("/watchController/getWatchInfo", "/watchController/getMultivariantPlaylist.m3u8",
                                      "/watchController/getM3u8Content.m3u8"), "GET"))
    upload = None if creation_base_url is None else build_upload_application(
        database_provider, users.cycle, local_clock=local_clock, worker=worker, datacenter=datacenter,
        internal_base_url=creation_base_url, local_timezone=display_timezone,
    )
    protected = set(_PROTECTED)
    if my_videos:
        methods[MY_VIDEOS] = "GET"
        protected.add(MY_VIDEOS)
    if upload is not None:
        methods["/video/create"] = "POST"
        methods["/video/getVideoStatus"] = "GET"
        protected.update({"/video/create", "/video/getVideoStatus"})
    file_uploads = None if upload_objects is None else build_file_upload_application(
        database_provider, users.cycle, upload_objects,
    )
    if file_uploads is not None:
        methods.update(dict.fromkeys(FILE_UPLOAD_ROUTES, "GET"))
        protected.update(FILE_UPLOAD_ROUTES)
    local_covers = None
    if local_cover_access_base_url is not None:
        local_covers = LocalCoverApplication(LocalCovers(
            MongoLocalCovers(database_provider), upload_objects,
            build_upload_identifiers(database_provider, local_clock, worker, datacenter),
            lambda: datetime.now(UTC), display_timezone, local_cover_access_base_url,
        ), users.cycle)
        methods.update(LOCAL_COVER_METHODS)
        protected.update(LOCAL_COVER_METHODS)
    local_transcodes = None
    if local_transcode_registration or local_transcode_finish is not None:
        registration = LocalTranscodes(
            MongoLocalTranscodes(database_provider), upload_objects, lambda: datetime.now(UTC), display_timezone,
        ) if local_transcode_registration else None
        local_transcodes = LocalTranscodeApplication(registration, users.cycle, local_transcode_finish)
        methods.update(local_transcodes.methods)
        protected.update(local_transcodes.methods)
    comment_queries = Comments(MongoCommentReads(database_provider))
    comment_commands = CommentWrites(MongoCommentWrites(database_provider), lambda: datetime.now(UTC))
    comments = None
    if public_comment_reads:
        comments = CommentReadApplication(comment_queries, users.cycle)
        methods.update(COMMENT_READ_METHODS)
    writes = None
    if comment_writes:
        writes = CommentWriteApplication(comment_commands, users.cycle)
        methods.update(COMMENT_WRITE_METHODS)
        protected.update(COMMENT_WRITE_METHODS)
    raw_completion = None
    if raw_completion_queue is not None:
        raw_completion = RawCompletionApplication(
            RawCompletionRequests(MongoRawFileCompletion(database_provider), raw_completion_queue), users.cycle)
        methods[RAW_COMPLETION_PATH] = "GET"
        protected.add(RAW_COMPLETION_PATH)
    reactions = None
    if video_reactions:
        reactions = VideoReactionApplication(VideoReactions(MongoVideoReactions(database_provider),
                                                           lambda: datetime.now(UTC)), users.cycle)
        methods.update(VIDEO_REACTION_METHODS)
        protected.update(VIDEO_REACTION_PROTECTED)
    subscriptions = None
    if subscription_reads:
        subscriptions = SubscriptionReadApplication(
            Subscriptions(MongoSubscriptionReads(database_provider)), users.cycle)
        methods.update(SUBSCRIPTION_READ_METHODS)
        protected.update(SUBSCRIPTION_READ_METHODS)
    subscription_mutations = None
    if subscription_writes:
        subscription_mutations = SubscriptionWriteApplication(
            SubscriptionWrites(MongoSubscriptionWrites(database_provider), lambda: datetime.now(UTC)), users.cycle)
        methods.update(SUBSCRIPTION_WRITE_METHODS)
        protected.update(SUBSCRIPTION_WRITE_METHODS)
    notifications = None
    if notification_reads or notification_writes:
        notifications = NotificationApplication(
            notifications=Notifications(store=MongoNotifications(database_provider)), cycle=users.cycle,
            reads_enabled=notification_reads, writes_enabled=notification_writes,
        )
        methods.update(notifications.methods)
    if cloud_callback is not None:
        methods[YOUTUBE_COVER_CALLBACK_PATH] = "GET"
        if cloud_callback.callbacks is not None:
            methods[CALLBACK_PATH] = "POST"
        if cloud_callback.youtube_covers is None:
            if cloud_callback.callbacks is None:
                raise ValueError("Cover completion is required without cloud task callbacks")
            cloud_callback = replace(cloud_callback, youtube_covers=YoutubeCoverCompletion(
                MongoLocalCovers(database_provider), cloud_callback.callbacks.objects, lambda: datetime.now(UTC),
            ))
    shares = None
    if share_links:
        shares = ShareApplication(ShareLinks(MongoShareLinks(database_provider), lambda: uuid4().hex[:8],
                                             lambda: datetime.now(UTC)), users.cycle)
        methods.update({CREATE: "GET", STATS: "GET"})
    playlists = None
    if playlist_crud:
        playlists = PlaylistCrudApplication(MongoPlaylists(database_provider, display_timezone), users.cycle)
        methods.update(PLAYLIST_METHODS)
        protected.update(PLAYLIST_PROTECTED)
    app_versions = None
    if app_version_admin_key is not None:
        app_versions = AppVersionApplication(
            AppVersions(MongoAppVersions(database_provider), lambda: datetime.now(UTC)),
            users.cycle, app_version_admin_key)
        methods.update(APP_VERSION_METHODS)
    file_access = None
    if file_redirects is not None:
        file_access = FileAccessApplication(file_redirects, users.cycle, file_access_events, access_fees)
        methods[FILE_ACCESS_PATH] = "GET"
    admin = None
    video_entities = VideoAdmin(MongoVideoAdmin(database_provider, lambda: datetime.now(UTC)))
    deletion = None
    if video_admin or openapi_video_delete:
        bucket = getattr(urls, "bucket", None)
        if bucket is not None:
            logger = logging.getLogger(__name__)
            deletion = VideoDeletion(
                MongoVideoDeletion(database_provider, lambda: datetime.now(UTC)),
                lambda step: logger.warning("Video deletion continued after %s failed", step),
                OssVideoDeletion(bucket),
                lambda video_id, step, key: logger.warning(
                    "Video deletion left an OSS object: videoId=%s step=%s key=%r", video_id, step, key),
            )
    if video_admin or raw_download_urls is not None or video_detail:
        def download(file_id):
            key = users.profiles.avatar_files.key_for_file(file_id) if file_id else None
            if not key:
                raise VideoStatusError(31, "文件不存在, fileId = " + (file_id or "null"))
            return raw_download_urls.sign(key, 2 * 60 * 60)

        admin = VideoAdminApplication(video_entities, users.cycle, covers.signed_one, display_date, deletion,
                                      management=video_admin,
                                      raw_download=download if raw_download_urls is not None else None,
                                      detail=video_detail)
        methods.update((path, method) for path, method in ADMIN_METHODS.items() if admin.matches(path))
        protected.update(path for path in (INFO, SETTINGS, DELETE, RAW_DOWNLOAD) if admin.matches(path))
    statistics = None
    bills = None
    if traffic_statistics:
        statistics = TrafficStatisticsApplication(TrafficStatistics(MongoTrafficReads(database_provider)), users.cycle)
        methods.update(STATISTICS_METHODS)
        bills = BillApplication(Bills(MongoBillReads(database_provider)), users.cycle)
        methods.update(BILL_METHODS)
        protected.update(BILL_METHODS)
    metadata = None if object_metadata is None else ObjectMetadataApplication(
        VideoObjectMetadata(MongoVideoStatus(database_provider), object_metadata), users.cycle.identities)
    exception_logs = ExceptionLogApplication(MongoExceptionJournal(database_provider, lambda: datetime.now(UTC)),
                                             users.cycle)
    methods.update(EXCEPTION_LOG_METHODS)
    def oauth_clock():
        return datetime.now(UTC)

    oauth_routes = None
    if oauth_exchange:
        import bcrypt

        from video_serverless.adapters.mongo_oauth import MongoOAuthStore
        from video_serverless.business.oauth import OAuthTokens

        # The integrated backend uses the existing OAuth collections and indexes.
        oauth = OAuthTokens(store=MongoOAuthStore(database_provider=database_provider), clock=oauth_clock,
                            new_token=lambda: uuid4().hex, check_password=bcrypt.checkpw)
        oauth_routes = OAuthRoutes(tokens=oauth, cycle=users.cycle)
    else:
        oauth = OAuthAccess(store=MongoOAuthAccess(database_provider), clock=oauth_clock)
    openapi_users = OpenAPIUserApplication(
        video_patch=openapi_video_patch,
        video_creation=upload.creation if openapi_video_create and upload is not None else None,
        video_deletion=deletion if openapi_video_delete else None,
        rate_status=MongoRateLimitStore(database_provider).status,
        users=OpenAPIUsers(users.users), oauth=oauth, cycle=users.cycle, videos=videos, video_admin=video_entities,
        signed_cover=covers.signed_one, comment_queries=comment_queries, comment_commands=comment_commands,
        comment_delete_enabled=comment_writes,
        upload_complete=raw_completion.accept if raw_completion is not None else None,
        upload_credentials=file_uploads.credentials if file_uploads is not None else None,
        playlists=playlists.store if playlists is not None else None,
        notifications=(
            notifications.notifications if notifications is not None and notifications.reads_enabled else None
        ),
    )
    webhook_routes = None
    if openapi_webhooks:
        webhooks = OpenAPIWebhooks(MongoOpenAPIWebhooks(database_provider), oauth.clock, lambda: uuid4().hex)
        webhook_routes = OpenAPIWebhookRoutes(webhooks, oauth, users.cycle)
    backfill_routes = None if backfill is None else OssAccessBackfillRoutes(backfill=backfill, cycle=users.cycle)
    routing = RoutingApplication(methods, frozenset(protected), users.cycle)
    return BackendApplication(users, PublicVideoApplication(videos, users.cycle, my_videos),
                              SearchApplication(search, users.cycle), watch, viewing, routing, upload, file_uploads,
                              local_covers, local_transcodes, comments, writes, reactions, subscriptions,
                              subscription_mutations, notifications, raw_completion, playlists, shares,
                              cloud_callback, traffic_statistics=statistics, video_admin=admin,
                              object_metadata=metadata, app_versions=app_versions, file_access=file_access,
                              bills=bills, exception_logs=exception_logs, openapi_users=openapi_users,
                              openapi_webhooks=webhook_routes, task_events=events,
                              task_deadlines=deadlines, access_fee_outbox=access_fees,
                              oss_access_batches=log_batches if oss_access_batches else None,
                              oss_access_backfill=backfill_routes, rate_limits=rate_limits,
                              oss_access_daily=access_daily, oss_inventory_daily=inventory_daily,
                              openapi_docs=OpenAPIDocRoutes(oauth=oauth) if openapi_docs else None,
                              oauth_exchange=oauth_routes)
