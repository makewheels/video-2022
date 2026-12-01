"""Single-exchange FC HTTP adapter. MPS signing and job lookup belong to its transport."""

import json
from http.client import HTTPSConnection
from urllib.parse import urlsplit


class FcHttpClient:
    def __init__(self, urls, invoke_secret, timeout=30):
        self.urls = urls
        self.secret = invoke_secret
        self.timeout = timeout

    def submit(self, provider, payload):
        url = urlsplit(self.urls[provider])
        if url.scheme != "https" or not url.hostname or not self.secret:
            raise ValueError("Missing FC HTTPS endpoint or invoke secret")
        connection = HTTPSConnection(url.hostname, url.port, timeout=self.timeout)
        try:
            path = url.path or "/"
            if url.query:
                path += "?" + url.query
            connection.request("POST", path, json.dumps(payload, ensure_ascii=False).encode(), {
                "X-Fc-Invocation-Type": "Async", "X-Invoke-Secret": self.secret,
                "Content-Type": "application/json;charset=UTF-8"})
            response = connection.getresponse()
            return response.status, response.getheader("X-Fc-Request-Id")
        finally:
            connection.close()


class MpsSubmitClient:
    def __init__(self, signed_transport):
        self.transport = signed_transport

    def submit(self, operation, payload):
        return self.transport(operation, payload)
