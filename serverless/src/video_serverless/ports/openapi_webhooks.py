from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

DEVELOPER_DELIVERY = "developer"
OPENAPI_DELIVERY = "openapi"


class WebhookConfigStore(Protocol):
    def insert_config(self, fields: dict) -> dict: ...
    def list_configs(self, app_id: str) -> list[dict]: ...
    def delete_config(self, config_id: str) -> None: ...


class WebhookDeliveryStore(Protocol):
    def subscriptions(self, app_id: str, event: str) -> list[dict]: ...
    def insert_delivery(self, fields: dict) -> str: ...
    def save_delivery(self, delivery_id: str, fields: dict) -> None: ...


class RecoverableWebhookStore(Protocol):
    def enqueue_delivery(self, fields: dict) -> None: ...
    def due_deliveries(self, now: datetime, limit: int) -> Iterable[dict]: ...
    def change_delivery(self, observed: dict, fields: dict) -> dict | None: ...


class WebhookRequestError(ValueError):
    """The HTTP request could not be built, before any transport attempt."""


class WebhookSender(Protocol):
    def __call__(
        self, url: str | None, body: bytes, headers: dict[str, str], *, connect_timeout: int, request_timeout: int
    ) -> tuple[int, str | None]: ...
