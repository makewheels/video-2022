"""Minimal stdlib-only Tencent Cloud SCF client and HTTP helpers (TC3-HMAC-SHA256)."""

import base64
import datetime
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.request

ENDPOINTS = {"scf": "scf.tencentcloudapi.com"}
VERSIONS = {"scf": "2018-04-16"}
MAX_ZIP_BASE64 = 50_000_000


class ScfApiError(RuntimeError):
    """Controlled error whose message never contains credentials or signed URLs."""


def _hm(key, message):
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


class Tc3Client:
    def __init__(self, secret_id, secret_key, *, region="ap-beijing", service="scf",
                 timeout=180, clock=time.time, opener=None):
        if not secret_id or not secret_key:
            raise ScfApiError("Tencent Cloud credentials are not configured")
        self.secret_id = secret_id
        self._secret_key = secret_key
        self.region = region
        self.service = service
        self.version = VERSIONS[service]
        self.endpoint = ENDPOINTS[service]
        self.timeout = timeout
        self.clock = clock
        self.opener = opener or urllib.request.urlopen

    def authorization(self, action, body, timestamp):
        date = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).strftime("%Y-%m-%d")
        content_type = "application/json; charset=utf-8"
        canonical_headers = f"content-type:{content_type}\nhost:{self.endpoint}\nx-tc-action:{action.lower()}\n"
        signed_headers = "content-type;host;x-tc-action"
        payload_hash = hashlib.sha256(body).hexdigest()
        canonical = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
        scope = f"{date}/{self.service}/tc3_request"
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        string_to_sign = f"TC3-HMAC-SHA256\n{timestamp}\n{scope}\n{digest}"
        key = _hm(("TC3" + self._secret_key).encode("utf-8"), date)
        key = _hm(_hm(key, self.service), "tc3_request")
        signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return (f"TC3-HMAC-SHA256 Credential={self.secret_id}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}")

    def call(self, action, payload=None):
        body = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        timestamp = int(self.clock())
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Host": self.endpoint,
            "X-TC-Action": action,
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": self.version,
            "Authorization": self.authorization(action, body, timestamp),
        }
        if self.region:
            headers["X-TC-Region"] = self.region
        request = urllib.request.Request(
            f"https://{self.endpoint}/", data=body, headers=headers, method="POST")
        try:
            with self.opener(request, timeout=self.timeout) as response:
                raw = response.read()
            data = json.loads(raw.decode("utf-8"))["Response"]
        except Exception:
            raise ScfApiError(f"{action} request failed (transport or envelope)") from None
        if "Error" in data:
            code = re.sub(r"[^A-Za-z0-9._-]", "", str(data["Error"].get("Code", "Unknown")))[:120]
            raise ScfApiError(f"{action} rejected by Tencent Cloud: {code}")
        return data


class ScfFunctions:
    def __init__(self, client):
        self.client = client

    def get(self, name):
        return self.client.call("GetFunction", {"FunctionName": name})

    def address(self, name):
        return self.client.call("GetFunctionAddress", {"FunctionName": name})

    def update_code(self, name, archive, handler="index.main_handler"):
        encoded = base64.b64encode(archive).decode("ascii")
        if len(encoded) > MAX_ZIP_BASE64:
            raise ScfApiError("Function ZIP exceeds inline SCF upload limit")
        return self.client.call("UpdateFunctionCode", {
            "FunctionName": name, "Handler": handler, "ZipFile": encoded,
        })

    def update_environment(self, name, variables, *, timeout, memory_size):
        rows = [{"Key": key, "Value": variables[key]} for key in sorted(variables)]
        return self.client.call("UpdateFunctionConfiguration", {
            "FunctionName": name, "Environment": {"Variables": rows},
            "Timeout": timeout, "MemorySize": memory_size,
            "ClsLogsetId": "", "ClsTopicId": "",
        })

    def publish_version(self, name, description):
        data = self.client.call("PublishVersion", {
            "FunctionName": name, "Description": description[:256],
        })
        return str(data.get("Version", ""))

    def wait_active(self, name, *, previous_mod_time=None, sleep=time.sleep,
                    timeout_seconds=180, interval=3):
        deadline = time.monotonic() + timeout_seconds
        last = None
        while True:
            last = self.get(name)
            status = last.get("Status")
            mod_changed = previous_mod_time is None or last.get("ModTime") != previous_mod_time
            if status == "Active" and mod_changed:
                return last
            if status in {"DeleteFailed", "CreateFailed", "UpdateFailed"} or time.monotonic() >= deadline:
                raise ScfApiError(f"Function did not become Active in time (status={status})")
            sleep(interval)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _default_opener(request, timeout):
    opener = urllib.request.build_opener(_NoRedirect)
    return opener.open(request, timeout=timeout)


def download_url(url, *, opener=_default_opener, timeout=120):
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ScfApiError("Function code download URL must be HTTPS")
    try:
        with opener(url, timeout=timeout) as response:
            return response.read()
    except Exception:
        raise ScfApiError("Function code download failed") from None


def http_request(url, *, method="GET", headers=None, body=None, timeout=30, opener=_default_opener):
    """Return (status_code, text); 0 on transport failure so smoke retries can handle cold starts."""
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with opener(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except Exception:
        return 0, ""
