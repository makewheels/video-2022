"""Wire encoding and signing for the OpenAPI v1 publisher."""

import hmac
import json
import re

from video_serverless.adapters.mongo_openapi_webhooks import MongoOpenAPIWebhooks
from video_serverless.business.openapi_webhooks import WebhookDispatch, WebhookEventPublisher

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


def build_event_publisher(database_provider, *, clock, send, submit, sleep):
    store = MongoOpenAPIWebhooks(database_provider)
    dispatch = WebhookDispatch(store, clock, encode_payload, sign_payload, send, submit, sleep)
    return WebhookEventPublisher(store.video_app_id, dispatch)
