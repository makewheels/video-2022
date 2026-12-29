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
from urllib.parse import quote

ENDPOINTS = {"scf": "scf.tencentcloudapi.com"}
VERSIONS = {"scf": "2018-04-16"}
# Official inline ZipFile cap is 20M; keep base64 conservatively below it via COS staging above this.
MAX_ZIP_BASE64 = 19_000_000
STAGING_COS_BUCKET = "video-2022-code-1253319037"
STAGING_KEY_PREFIX = "scf-release-staging/"
LIFECYCLE_BODY = (
    '<LifecycleConfiguration><Rule><ID>expire-scf-staging</ID>'
    f'<Filter><Prefix>{STAGING_KEY_PREFIX}</Prefix></Filter>'
    '<Status>Enabled</Status><Expiration><Days>1</Days></Expiration></Rule></LifecycleConfiguration>'
).encode("utf-8")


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


class CosHttpError(ScfApiError):
    def __init__(self, status, body):
        super().__init__(f"COS request failed with HTTP {status}")
        self.status = status
        self.body = body


class CosBucket:
    """Minimal COS XML PUT/DELETE client using COS V5 HMAC-SHA1 request signing."""

    def __init__(self, name, region, secret_id, secret_key, *, clock=time.time, opener=None):
        self.name = name
        self.region = region
        self._ak = secret_id
        self._sk = secret_key
        self.clock = clock
        self.opener = opener or urllib.request.urlopen

    def _send(self, method, path, params="", body=None, extra_headers=None):
        host = f"{self.name}.cos.{self.region}.myqcloud.com"
        now = int(self.clock())
        key_time = f"{now};{now + 3600}"
        sign_key = hmac.new(self._sk.encode(), key_time.encode(), hashlib.sha1).hexdigest()
        http_string = f"{method.lower()}\n{path}\n\nhost={host}\n"
        string_to_sign = f"sha1\n{key_time}\n{hashlib.sha1(http_string.encode()).hexdigest()}\n"
        sig = hmac.new(sign_key.encode(), string_to_sign.encode(), hashlib.sha1).hexdigest()
        auth = (f"q-sign-algorithm=sha1&q-ak={self._ak}&q-sign-time={key_time}&q-key-time={key_time}"
                f"&q-header-list=host&q-url-param-list=&q-signature={sig}")
        headers = {"Host": host, "Authorization": auth, **(extra_headers or {})}
        # Subresource queries (e.g. "lifecycle=") are sent as ?lifecycle and omitted from HttpString,
        # matching COS's canonical request format when q-url-param-list is empty.
        sub = params[:-1] if params.endswith("=") else params
        url = f"https://{host}{path}" + (f"?{sub}" if sub else "")
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self.opener(request, timeout=180) as response:
                return getattr(response, "status", 200)
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace")[:4000]
            raise CosHttpError(error.code, body) from None
        except Exception:
            raise ScfApiError(f"COS {method} failed on staging bucket ({path})") from None

    def ensure_bucket(self):
        try:
            self._send("PUT", "/")
        except CosHttpError as error:
            # A scoped sub-account gets BucketAlreadyExists (not BucketAlreadyOwnedByYou) when the
            # bucket already exists; the lifecycle PUT below still proves ownership and permission.
            already = error.status == 409 and (
                "BucketAlreadyOwnedByYou" in error.body or "BucketAlreadyExists" in error.body
            )
            if not already:
                raise
        md5_b64 = base64.b64encode(hashlib.md5(LIFECYCLE_BODY).digest()).decode("ascii")
        self._send("PUT", "/", params="lifecycle=", body=LIFECYCLE_BODY,
                   extra_headers={"Content-MD5": md5_b64, "Content-Type": "application/xml"})

    def put_object(self, key, data):
        self._send("PUT", "/" + quote(key, safe="/"), body=data,
                   extra_headers={"Content-Type": "application/zip"})

    def delete_object(self, key):
        self._send("DELETE", "/" + quote(key, safe="/"))


class ScfFunctions:
    def __init__(self, client, *, cos_client=None):
        self.client = client
        self.cos_client = cos_client
        self._staged = []

    def get(self, name):
        return self.client.call("GetFunction", {"FunctionName": name})

    def address(self, name):
        return self.client.call("GetFunctionAddress", {"FunctionName": name})

    def create(self, name, archive, *, runtime, handler, description, environment, timeout, memory_size):
        """Create an Event function with CLS auto-creation explicitly disabled."""
        return self.client.call("CreateFunction", {
            "FunctionName": name, "Runtime": runtime, "Handler": handler, "Type": "Event",
            "Description": description[:256], "Timeout": timeout, "MemorySize": memory_size,
            "Environment": {"Variables": [{"Key": k, "Value": environment[k]} for k in sorted(environment)]},
            "Code": {"ZipFile": base64.b64encode(archive).decode("ascii")},
            "AutoCreateClsTopic": "FALSE", "AutoDeployClsTopicIndex": "FALSE",
            "ClsLogsetId": "", "ClsTopicId": "",
        })

    def update_code(self, name, archive, handler="index.main_handler"):
        encoded = base64.b64encode(archive).decode("ascii")
        if len(encoded) <= MAX_ZIP_BASE64:
            return self.client.call("UpdateFunctionCode", {
                "FunctionName": name, "Handler": handler, "ZipFile": encoded,
            })
        if self.cos_client is None:
            raise ScfApiError("Large ZIP requires a configured COS staging client")
        digest = hashlib.sha256(archive).hexdigest()
        key = STAGING_KEY_PREFIX + digest + ".zip"
        if not self._staged:
            self.cos_client.ensure_bucket()
        self.cos_client.put_object(key, archive)
        self._staged.append(key)
        return self.client.call("UpdateFunctionCode", {
            "FunctionName": name, "Handler": handler,
            "CosBucketName": self.cos_client.name, "CosObjectName": key,
            "CosBucketRegion": self.cos_client.region,
        })

    def cleanup_staged(self):
        for key in list(self._staged):
            try:
                self.cos_client.delete_object(key)
            except ScfApiError:
                pass  # 1-day bucket lifecycle rule is the backstop; bucket is private and free when empty.
            self._staged.remove(key)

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
        version = data.get("FunctionVersion") or data.get("Version")
        if version in (None, ""):
            raise ScfApiError("PublishVersion returned no version identifier")
        return str(version)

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
