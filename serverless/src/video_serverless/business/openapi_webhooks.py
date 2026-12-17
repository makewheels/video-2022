from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from video_serverless.ports.openapi_webhooks import (
    WebhookConfigStore,
    WebhookDeliveryStore,
    WebhookRequestError,
    WebhookSender,
)

OPENAPI_MAX_ATTEMPTS = 5


def millisecond_time(now: datetime) -> datetime:
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _require_app(app_id: str | None) -> str:
    if app_id is None:
        raise RuntimeError("OAuth app context not found")
    return app_id


@dataclass(frozen=True)
class OpenAPIWebhooks:
    store: WebhookConfigStore
    clock: Callable[[], datetime]
    new_secret: Callable[[], str]

    def register(self, app_id: str | None, url: str | None, events: list[str | None] | None) -> dict:
        app_id = _require_app(app_id)
        secret = self.new_secret()
        return self.store.insert_config(dict(
            appId=app_id, url=url, events=events, secret=secret, status="active",
            createTime=millisecond_time(self.clock()), updateTime=millisecond_time(self.clock()),
        ))

    def list(self, app_id: str | None) -> list[dict]:
        return self.store.list_configs(_require_app(app_id))

    def delete(self, app_id: str | None, config_id: str) -> None:
        _require_app(app_id)
        self.store.delete_config(config_id)


def _truncate(response: str | None) -> str | None:
    if response is None:
        return None
    units = response.encode("utf-16-le", errors="surrogatepass")
    return units[:4000].decode("utf-16-le", errors="surrogatepass")


def send_signed(send: WebhookSender, url: str | None, event: str, body: bytes, signature: str) -> dict:
    headers = {"Content-Type": "application/json", "X-Webhook-Signature": "sha256=" + signature,
               "X-Webhook-Event": event}
    try:
        status, response = send(url, body, headers, connect_timeout=10, request_timeout=15)
    except WebhookRequestError:
        return {}
    except Exception as error:
        status, response = 0, str(error) or None
    return {"httpStatusCode": status, "responseBody": _truncate(response)}


@dataclass(frozen=True)
class WebhookDispatch:
    store: WebhookDeliveryStore
    clock: Callable[[], datetime]
    encode: Callable[[dict], str]
    sign: Callable[[str, bytes], str]
    send: WebhookSender | None = None
    submit: Callable[[Callable[[], None]], object] | None = None
    sleep: Callable[[int], None] | None = None
    enqueue: Callable[[dict, dict], None] | None = None

    def dispatch(self, app_id: str, event: str, data: dict) -> None:
        configs = self.store.subscriptions(app_id, event)
        if not configs:
            return
        timestamp = (self.clock() - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)
        # Fastjson's default JSONObject uses HashMap order for these keys.
        payload = self.encode({"data": data, "event": event, "timestamp": timestamp})
        for config in configs:
            delivery = dict(webhookConfigId=config["id"], event=event, payload=payload, status="pending",
                            attemptCount=0, createTime=millisecond_time(self.clock()))
            if self.enqueue is not None:
                self.enqueue(config, delivery)
                continue
            delivery_id = self.store.insert_delivery(delivery.copy())
            self.submit(lambda config=config, delivery=delivery, delivery_id=delivery_id:
                        self._deliver(config, delivery_id, delivery))

    def _deliver(self, config: dict, delivery_id: str, delivery: dict) -> None:
        for attempt in range(1, OPENAPI_MAX_ATTEMPTS + 1):
            delivery.update(attemptCount=attempt, lastAttemptTime=millisecond_time(self.clock()))
            self._attempt(config, delivery)
            if 200 <= delivery.get("httpStatusCode", 0) < 300:
                delivery["status"] = "success"
                self.store.save_delivery(delivery_id, delivery.copy())
                return
            self.store.save_delivery(delivery_id, delivery.copy())
            if attempt < OPENAPI_MAX_ATTEMPTS:
                try:
                    self.sleep(2**attempt)
                except InterruptedError:
                    break
        delivery["status"] = "failed"
        self.store.save_delivery(delivery_id, delivery.copy())

    def _attempt(self, config: dict, delivery: dict) -> None:
        body = delivery["payload"].encode("utf-8")
        try:
            signature = self.sign(config["secret"], body)
        except Exception:
            # Java signs before constructing or sending the HTTP request.
            return
        delivery.update(send_signed(self.send, config["url"], delivery["event"], body, signature))


@dataclass(frozen=True)
class WebhookEventPublisher:
    video_app_id: Callable[[str], str | None]
    dispatcher: WebhookDispatch

    def _publish(self, video_id: str, event: str, **fields: str | None) -> None:
        app_id = self.video_app_id(video_id)
        if app_id and app_id.strip():
            data = {"videoId": video_id, **{key: value for key, value in fields.items() if value is not None}}
            self.dispatcher.dispatch(app_id, event, data)

    def publish_video_upload_completed(self, video_id: str, user_id: str | None) -> None:
        self._publish(video_id, "video.upload.completed", userId=user_id)

    def publish_transcode_completed(self, video_id: str, transcode_id: str | None, resolution: str | None) -> None:
        self._publish(video_id, "video.transcode.completed", transcodeId=transcode_id, resolution=resolution)

    def publish_transcode_failed(self, video_id: str, transcode_id: str | None) -> None:
        self._publish(video_id, "video.transcode.failed", transcodeId=transcode_id)

    def publish_video_deleted(self, video_id: str) -> None:
        self._publish(video_id, "video.deleted")
