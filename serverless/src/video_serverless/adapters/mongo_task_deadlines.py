"""Use the raw inbox lease CAS and deadline index for bounded recovery."""


def build_task_deadline_store(database_provider, inbox=None):
    if inbox is not None:
        return inbox

    from video_serverless.adapters.mongo_task_inbox import MongoTaskInbox

    return MongoTaskInbox(database_provider)
