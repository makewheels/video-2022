"""One signed legacy webhook POST. Redirects and retries are not followed."""

import hmac
import json
import logging
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit


def post_webhook(url: str, event: str, envelope: dict, secret: str) -> int | None:
    body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signature = hmac.digest(secret.encode("utf-8"), body, "sha256").hex()
    headers = {"Content-Type": "application/json", "X-Webhook-Event": event,
               "X-Webhook-Signature": "sha256=" + signature}
    try:
        target = urlsplit(url)
        if target.scheme not in ("https", "http") or not target.hostname:
            return None
        connection_type = HTTPSConnection if target.scheme == "https" else HTTPConnection
        connection = connection_type(target.hostname, target.port, timeout=10)
        try:
            connection.connect()
            connection.sock.settimeout(15)
            path = target.path or "/"
            if target.query:
                path += "?" + target.query
            connection.request("POST", path, body=body, headers=headers)
            status = connection.getresponse().status
            logging.getLogger(__name__).info("Webhook response status=%d", status)
            return status
        finally:
            connection.close()
    except (ValueError, OSError, HTTPException):
        logging.getLogger(__name__).warning("Webhook delivery failed")
        return None
