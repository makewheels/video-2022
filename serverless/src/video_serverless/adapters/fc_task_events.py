"""Use the existing Mongo mailbox and raw command worker for private FC events."""

import logging


class MongoEventInbox:
    def __init__(self, inbox, delivery, deadlines=None):
        self.inbox = inbox
        self.delivery = delivery
        self.deadlines = deadlines

    def pending(self, now, batch_size):
        # A zero Mongo limit removes the cap. Batch size only controls cursor fetches.
        return self.delivery.pending(now, 0).sort("_id", 1).batch_size(batch_size)

    def due(self, now, batch_size):
        if self.deadlines is not None:
            return self.deadlines.due(now, batch_size, include_retries=True)
        return self.inbox.due(now, 0).sort("_id", 1).batch_size(batch_size)


def build_task_events(queue, worker):
    from video_serverless.adapters.mongo_task_inbox import MongoRawDelivery
    from video_serverless.business.task_events import TaskEvents
    from video_serverless.recovery_application import RecoveryApplication

    inbox = MongoEventInbox(queue.inbox, MongoRawDelivery(queue.inbox), queue.deadlines)
    logger = logging.getLogger(__name__)
    return TaskEvents(RecoveryApplication(queue, worker), queue.inbox, inbox, queue.clock,
                      lambda task_id, reason: logger.info("Task event skipped task=%r reason=%s", task_id, reason),
                      task_deadlines=queue.deadlines is not None)
