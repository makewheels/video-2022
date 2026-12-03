"""Opt-in internal registration only; no HTTP routes, environment reads or cloud-client creation."""

import logging
from dataclasses import replace

from video_serverless.adapters.mongo_output_registration import MongoOutputRegistration
from video_serverless.adapters.mongo_video_deletion import write_for_live_video
from video_serverless.adapters.oss_output_registration import OssOutputRegistration
from video_serverless.business.local_output_registration import LocalOutputRegistration


def build_local_output_registration(database_provider, bucket, http_get, ids, clock):
    warning = logging.getLogger(__name__).warning
    return LocalOutputRegistration(MongoOutputRegistration(database_provider, clock),
                                   OssOutputRegistration(bucket, http_get, warning), ids, clock, warning)


def build_local_scan_application(database_provider, bucket, http_get, ids, clock, on_ready):
    from video_serverless.adapters.mongo_video_readiness import MongoScanReadiness
    from video_serverless.business.video_readiness import VideoReadiness
    from video_serverless.local_scan_application import LocalScanApplication

    registration = build_local_output_registration(database_provider, bucket, http_get, ids, clock)

    def atomic_scan(video_id, file_id):
        db = database_provider()

        def scan(session):
            notifications = []
            store = MongoOutputRegistration(lambda: db, clock, session=session)
            readiness = VideoReadiness(MongoScanReadiness(lambda: db, session=session))
            app = LocalScanApplication(replace(registration, store=store), readiness, notifications.append)
            return app.scan(video_id, file_id), notifications

        result = write_for_live_video(db, video_id, scan)
        if result is None:
            return {"status": None, "pending": {}}
        response, notifications = result
        for ident in notifications:
            if registration.store.video_exists(ident):
                on_ready(ident)
        return response

    return LocalScanApplication(registration, VideoReadiness(MongoScanReadiness(database_provider)),
                                on_ready, atomic_scan)
