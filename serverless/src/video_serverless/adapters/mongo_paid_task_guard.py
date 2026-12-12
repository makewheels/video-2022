"""Reuse the majority-durable cloud inbox and its active-video CAS."""


def build_paid_task_store(database_provider, inbox=None):
    if inbox is not None:
        return inbox

    from video_serverless.adapters.mongo_cloud_tasks import MongoCloudTaskInbox

    return MongoCloudTaskInbox(database_provider)
