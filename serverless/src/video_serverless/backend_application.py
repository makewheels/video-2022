"""Explicit composition of implemented domains; no routes are installed at import time."""

from dataclasses import dataclass

from video_serverless.app_version_application import METHODS as APP_VERSION_METHODS
from video_serverless.app_version_application import AppVersionApplication
from video_serverless.bill_application import BILL_METHODS, BillApplication
from video_serverless.business.access_fee_outbox import AccessFeeOutbox
from video_serverless.business.oss_access_batches import OssAccessBatches
from video_serverless.business.oss_daily_collection import (
    OSS_ACCESS_DAILY,
    OSS_DAILY_ACTIONS,
    OssDailyCollection,
)
from video_serverless.business.task_deadlines import TaskDeadlines
from video_serverless.business.task_events import TaskEvents
from video_serverless.cloud_task_callback_application import (
    CALLBACK_PATH,
    YOUTUBE_COVER_CALLBACK_PATH,
    CloudTaskCallbackApplication,
)
from video_serverless.comment_application import COMMENT_READ_METHODS, CommentReadApplication
from video_serverless.comment_write_application import COMMENT_WRITE_METHODS, CommentWriteApplication
from video_serverless.exception_log_application import LOOKUP, ExceptionLogApplication
from video_serverless.file_access_application import FILE_ACCESS_PATH, FileAccessApplication
from video_serverless.file_upload_application import FILE_UPLOAD_ROUTES, FileUploadApplication
from video_serverless.http import Response
from video_serverless.local_cover_application import LOCAL_COVER_METHODS, LocalCoverApplication
from video_serverless.local_transcode_application import LOCAL_TRANSCODE_METHODS, LocalTranscodeApplication
from video_serverless.notification_application import NotificationApplication
from video_serverless.oauth_routes import OAUTH_EXCHANGE_PATHS, OAuthRoutes
from video_serverless.object_metadata_application import METADATA_PATH, ObjectMetadataApplication
from video_serverless.openapi_doc_routes import OpenAPIDocRoutes
from video_serverless.openapi_user_application import OpenAPIUserApplication
from video_serverless.openapi_webhook_routes import OpenAPIWebhookRoutes
from video_serverless.oss_access_backfill_routes import OssAccessBackfillRoutes
from video_serverless.playlist_application import PLAYLIST_ROUTES
from video_serverless.playlist_crud_application import METHODS as PLAYLIST_CRUD_METHODS
from video_serverless.playlist_crud_application import PlaylistCrudApplication
from video_serverless.ports.rate_limit import RateLimitStore
from video_serverless.ports.request_identity import RequestMetadata
from video_serverless.public_video_application import PublicVideoApplication
from video_serverless.raw_completion_application import RAW_COMPLETION_PATH, RawCompletionApplication
from video_serverless.request_cycle import CycleResult, unknown_error_response, with_rate_limit
from video_serverless.routing_application import RoutingApplication
from video_serverless.search_application import SearchApplication
from video_serverless.share_application import ShareApplication
from video_serverless.subscription_application import SUBSCRIPTION_READ_METHODS, SubscriptionReadApplication
from video_serverless.subscription_write_application import SUBSCRIPTION_WRITE_METHODS, SubscriptionWriteApplication
from video_serverless.traffic_statistics_application import STATISTICS_METHODS, TrafficStatisticsApplication
from video_serverless.upload_application import UploadApplication
from video_serverless.user_application import UserApplication
from video_serverless.video_admin_application import VideoAdminApplication
from video_serverless.video_reaction_application import VIDEO_REACTION_METHODS, VideoReactionApplication
from video_serverless.viewing_application import VIEWING_ROUTES, ViewingApplication
from video_serverless.watch_application import WatchApplication


@dataclass(frozen=True)
class BackendApplication:
    users: UserApplication
    public_videos: PublicVideoApplication
    search: SearchApplication
    watch: WatchApplication | None = None
    viewing: ViewingApplication | None = None
    routing: RoutingApplication | None = None
    upload: UploadApplication | None = None
    file_uploads: FileUploadApplication | None = None
    local_covers: LocalCoverApplication | None = None
    local_transcodes: LocalTranscodeApplication | None = None
    comments: CommentReadApplication | None = None
    comment_writes: CommentWriteApplication | None = None
    video_reactions: VideoReactionApplication | None = None
    subscriptions: SubscriptionReadApplication | None = None
    subscription_writes: SubscriptionWriteApplication | None = None
    notifications: NotificationApplication | None = None
    raw_completion: RawCompletionApplication | None = None
    playlists: PlaylistCrudApplication | None = None
    shares: ShareApplication | None = None

    cloud_callback: CloudTaskCallbackApplication | None = None

    app_versions: AppVersionApplication | None = None
    file_access: FileAccessApplication | None = None
    video_admin: VideoAdminApplication | None = None
    traffic_statistics: TrafficStatisticsApplication | None = None
    object_metadata: ObjectMetadataApplication | None = None
    bills: BillApplication | None = None
    exception_logs: ExceptionLogApplication | None = None
    openapi_users: OpenAPIUserApplication | None = None
    openapi_webhooks: OpenAPIWebhookRoutes | None = None
    task_events: TaskEvents | None = None
    oss_access_batches: OssAccessBatches | None = None
    oss_access_backfill: OssAccessBackfillRoutes | None = None
    task_deadlines: TaskDeadlines | None = None
    access_fee_outbox: AccessFeeOutbox | None = None
    rate_limits: RateLimitStore | None = None
    openapi_docs: OpenAPIDocRoutes | None = None
    oss_access_daily: OssDailyCollection | None = None
    oss_inventory_daily: OssDailyCollection | None = None
    oauth_exchange: OAuthRoutes | None = None

    read_only_preview: bool = False

    def handle_event(self, event):
        if self.read_only_preview:
            raise ValueError("Backend accepts HTTP only")
        if isinstance(event, dict) and event.get("action") in OSS_DAILY_ACTIONS:
            daily = self.oss_access_daily if event["action"] == OSS_ACCESS_DAILY else self.oss_inventory_daily
            if daily is None:
                raise ValueError("OSS daily collection is disabled")
            return daily.run(trigger_time=event.get("triggerTime"))
        if isinstance(event, dict) and event.get("action") == "access-fee-recover":
            if self.access_fee_outbox is None:
                raise ValueError("Access fee outbox is disabled")
            return self.access_fee_outbox.recover(event.get("limit", 100))
        if self.task_events is None:
            raise ValueError("Task events are disabled")
        return self.task_events.handle_event(event)

    def dispatch(self, request: RequestMetadata, body: bytes = b"") -> CycleResult:
        if self.read_only_preview:
            # The ordinary cycle persists both request and exception journals.
            if request.method != "GET" or request.path != "/video/getPublicVideoList":
                return CycleResult(Response.text("Read-only preview", 403), "not_started")
            try:
                response = self.public_videos.list_response(request)
            except Exception as error:
                response = unknown_error_response(error)
            return CycleResult(response, "not_started")
        # The Java servlet filter runs before routing and the MVC OAuth interceptor.
        if (self.cloud_callback is not None and self.cloud_callback.callbacks is None
                and request.path in {RAW_COMPLETION_PATH, CALLBACK_PATH}):
            return CycleResult(Response(503, b"", {}), "not_started")
        return with_rate_limit(request, lambda: self._dispatch(request, body), store=self.rate_limits)

    def _dispatch(self, request: RequestMetadata, body: bytes) -> CycleResult:
        if self.oauth_exchange is not None and request.method == "POST" and request.path in OAUTH_EXCHANGE_PATHS:
            return self.oauth_exchange.dispatch(request=request, body=body)
        if self.oss_access_backfill is not None and self.oss_access_backfill.matches(request.path):
            return self.oss_access_backfill.dispatch(request, body)
        if self.openapi_docs is not None and self.openapi_docs.matches(request.path):
            return self.openapi_docs.dispatch(request)
        if self.openapi_webhooks is not None and self.openapi_webhooks.matches(request.path):
            return self.openapi_webhooks.dispatch(request, body)
        if self.openapi_users is not None and self.openapi_users.matches(request.path):
            return self.openapi_users.dispatch(request, body)
        if self.app_versions is not None and request.path in APP_VERSION_METHODS:
            return self.app_versions.dispatch(request, body)
        if self.object_metadata is not None and request.path == METADATA_PATH:
            return self.object_metadata.dispatch(request)
        if self.cloud_callback is not None and request.path in {CALLBACK_PATH, YOUTUBE_COVER_CALLBACK_PATH}:
            return self.cloud_callback.dispatch(request, body)
        if self.routing is not None and request.method == "OPTIONS" and request.path in self.routing.methods:
            return self.routing.options(request)
        if self.exception_logs is not None and request.path == LOOKUP:
            return self.exception_logs.dispatch(request, body)
        if self.file_access is not None and request.path == FILE_ACCESS_PATH:
            return self.file_access.dispatch(request, body)
        if self.video_admin is not None and self.video_admin.matches(request.path):
            return self.video_admin.dispatch(request, body)
        if self.traffic_statistics is not None and request.path in STATISTICS_METHODS:
            return self.traffic_statistics.dispatch(request, body)
        if self.bills is not None and request.path in BILL_METHODS:
            return self.bills.dispatch(request, body)
        if self.playlists is not None and request.path in PLAYLIST_CRUD_METHODS:
            return self.playlists.dispatch(request, body)
        if self.shares is not None and self.shares.matches(request.path):
            return self.shares.dispatch(request, body)
        if self.subscriptions is not None and request.path in SUBSCRIPTION_READ_METHODS:
            return self.subscriptions.dispatch(request, body)
        if self.subscription_writes is not None and request.path in SUBSCRIPTION_WRITE_METHODS:
            return self.subscription_writes.dispatch(request, body)
        if self.notifications is not None and request.path in self.notifications.methods:
            return self.notifications.dispatch(request, body)
        if self.video_reactions is not None and request.path in VIDEO_REACTION_METHODS:
            return self.video_reactions.dispatch(request, body)
        if self.comments is not None and request.path in COMMENT_READ_METHODS:
            return self.comments.dispatch(request, body)
        if self.comment_writes is not None and request.path in COMMENT_WRITE_METHODS:
            return self.comment_writes.dispatch(request, body)
        if self.local_covers is not None and request.path in LOCAL_COVER_METHODS:
            return self.local_covers.dispatch(request, body)
        if self.local_transcodes is not None and request.path in LOCAL_TRANSCODE_METHODS:
            return self.local_transcodes.dispatch(request, body)
        if self.raw_completion is not None and request.path == RAW_COMPLETION_PATH:
            return self.raw_completion.dispatch(request, body)
        if self.upload is not None and request.path in {"/video/create", "/video/getVideoStatus"}:
            return self.upload.dispatch(request, body)
        if self.file_uploads is not None and request.path in FILE_UPLOAD_ROUTES:
            return self.file_uploads.dispatch(request, body)
        if self.viewing is not None and request.path in VIEWING_ROUTES:
            return self.viewing.dispatch(request, body)
        if self.watch is not None and request.path in PLAYLIST_ROUTES | {"/watchController/getWatchInfo"}:
            return self.watch.dispatch(request, body)
        if request.path == "/video/getPublicVideoList":
            return self.public_videos.dispatch(request, body)
        if request.path in {"/search", "/category/list"}:
            return self.search.dispatch(request, body)
        result = self.users.dispatch(request, body)
        return result if self.routing is None else self.routing.client_cors(request, result)
