"""Wire encoding and signing for the OpenAPI v1 publisher."""

import hmac
import json
import re

from video_serverless.adapters.mongo_openapi_webhooks import MongoOpenAPIWebhooks
from video_serverless.business.openapi_webhooks import WebhookDispatch, WebhookEventPublisher
from video_serverless.business.webhook_recovery import WebhookRecovery

_ESCAPES = re.compile(r"\\\\|\\u[0-9a-f]{4}|[\x7f-\x9f\u2028\u2029]")


def encode_payload(envelope: dict) -> str:
    # Fastjson escapes C1 controls and uses uppercase hex digits in Unicode escapes.
    def escape(match):
        value = match[0]
        return f"\\u{ord(value):04X}" if len(value) == 1 else value[:2] + value[2:].upper()

    text = _ESCAPES.sub(escape, json.dumps(envelope, ensure_ascii=False, separators=(",", ":")))
    return text.encode("utf-8", errors="replace").decode("utf-8")


def sign_payload(secret: str, body: bytes) -> str:
    if not secret:
        raise ValueError("Webhook signing secret is empty")
    return hmac.digest(secret.encode("utf-8"), body, "sha256").hex()


def build_webhook_delivery(database_provider, *, enabled=False, clock=None, send=None):
    if not enabled:
        return None
    if clock is None or send is None:
        raise ValueError("Webhook recovery requires an injected clock and sender")
    return WebhookRecovery(store=MongoOpenAPIWebhooks(database_provider), clock=clock,
                           encode=encode_payload, sign=sign_payload, send=send)


def build_event_publisher(database_provider, *, clock, send=None, submit=None, sleep=None, delivery=None):
    store = MongoOpenAPIWebhooks(database_provider)
    if delivery is None:
        if send is None or submit is None or sleep is None:
            raise ValueError("Webhook dispatch requires an injected sender, executor and sleep")
        dispatch = WebhookDispatch(store=store, clock=clock, encode=encode_payload, sign=sign_payload,
                                   send=send, submit=submit, sleep=sleep)
    else:
        if any(option is not None for option in (send, submit, sleep)):
            raise ValueError("Choose one webhook delivery owner")
        dispatch = WebhookDispatch(store=store, clock=clock, encode=encode_payload, sign=sign_payload,
                                   enqueue=delivery.enqueue_openapi)
    return WebhookEventPublisher(video_app_id=store.video_app_id, dispatcher=dispatch)
