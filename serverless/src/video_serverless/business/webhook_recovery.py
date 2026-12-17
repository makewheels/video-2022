"""Recover webhook deliveries without keeping an executor alive between attempts."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from video_serverless.business.openapi_webhooks import OPENAPI_MAX_ATTEMPTS, millisecond_time, send_signed
from video_serverless.ports.openapi_webhooks import (
    DEVELOPER_DELIVERY,
    OPENAPI_DELIVERY,
    RecoverableWebhookStore,
    WebhookSender,
)


@dataclass(frozen=True)
class WebhookRecovery:
    store: RecoverableWebhookStore
    clock: Callable[[], datetime]
    encode: Callable[[dict], str]
    sign: Callable[[str, bytes], str]
    send: WebhookSender

    def post_developer(self, url: str, event: str, envelope: dict, secret: str) -> None:
        delivery = dict(event=event, payload=self.encode(envelope), status="pending", attemptCount=0,
                        createTime=millisecond_time(self.clock()))
        self._enqueue(DEVELOPER_DELIVERY, url, secret, delivery)

    def enqueue_openapi(self, config: dict, delivery: dict) -> None:
        self._enqueue(OPENAPI_DELIVERY, config.get("url"), config.get("secret"), delivery)

    def _enqueue(self, kind, url, secret, delivery):
        try:
            signature = self.sign(secret, delivery["payload"].encode("utf-8"))
        except (ValueError, TypeError, AttributeError):
            signature = None
        self.store.enqueue_delivery({
            **delivery, "deliveryKind": kind, "url": url, "signature": signature,
            "deadline": delivery["createTime"],
        })

    def recover(self, limit: int = 100) -> int:
        if type(limit) is not int or limit < 1:
            raise ValueError("Positive integer scan limit required")
        changed = 0
        failures = []
        for observed in self.store.due_deliveries(millisecond_time(self.clock()), limit):
            try:
                changed += self.process(observed)
            except Exception as error:
                failures.append(error)
        if failures:
            raise ExceptionGroup("Webhook recovery failed", failures)
        return changed

    def process(self, observed: dict) -> bool:
        now = millisecond_time(self.clock())
        if observed["status"] != "pending" or observed["deadline"] > now:
            return False
        if observed.get("leased"):
            # A crashed worker may already have sent the request. Do not send it again.
            return self._dead(observed, now, "Delivery outcome unknown")
        attempt = observed["attemptCount"] + 1
        claimed = self.store.change_delivery(observed, {
            "leased": True, "attemptCount": attempt, "lastAttemptTime": now,
            "deadline": now + timedelta(minutes=1),
        })
        if claimed is None:
            return False
        now = millisecond_time(self.clock())
        if now >= claimed["deadline"]:
            return self._dead(claimed, now, "Delivery lease expired before send")
        outcome = {}
        if signature := claimed.get("signature"):
            outcome = send_signed(self.send, claimed.get("url"), claimed["event"],
                                  claimed["payload"].encode("utf-8"), signature)
        now = millisecond_time(self.clock())
        if now >= claimed["deadline"]:
            return self._dead(claimed, now, "Delivery outcome unknown")
        if 200 <= outcome.get("httpStatusCode", 0) < 300:
            return self.store.change_delivery(
                claimed, {**outcome, "status": "success", "deadline": None, "leased": None,
                          "url": None, "signature": None},
            ) is not None
        if claimed["deliveryKind"] == DEVELOPER_DELIVERY or attempt >= OPENAPI_MAX_ATTEMPTS:
            return self._dead(claimed, now, "Delivery attempt budget exhausted", **outcome)
        return self.store.change_delivery(
            claimed, {**outcome, "deadline": now + timedelta(seconds=2**attempt), "leased": None},
        ) is not None

    def _dead(self, observed, now, reason, **outcome):
        return self.store.change_delivery(observed, {
            **outcome, "status": "failed", "deadline": None, "leased": None,
            "url": None, "signature": None,
            "deadLetter": {"reason": reason, "time": now},
        }) is not None
