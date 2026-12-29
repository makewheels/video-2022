"""S3-compatible (AWS SigV4) presigning and STS RPC, using standard-library HTTPS."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from urllib.error import URLError
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from video_serverless.adapters.s3_storage import s3_endpoint
from video_serverless.ports.avatars import UploadCredentials

REGION = "cn-beijing"
ALGORITHM = "AWS4-HMAC-SHA256"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class ObjectStorageError(RuntimeError):
    pass


def _signature(secret, value):
    return base64.b64encode(hmac.new(secret.encode(), value.encode(), hashlib.sha1).digest()).decode()


def _hmac(key, message):
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def _signing_key(secret_key, date_stamp):
    key = _hmac(("AWS4" + secret_key).encode(), date_stamp)
    key = _hmac(key, REGION)
    key = _hmac(key, "s3")
    return _hmac(key, "aws4_request")


def _canonical_uri(key):
    return "/" + quote(key, safe="/~")


def _host(bucket, endpoint):
    return bucket + "." + urlsplit(s3_endpoint(endpoint)).netloc


def _amz_date(moment):
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def presign_get(*, bucket, endpoint, key, access_key_id, secret_key, session_token=None,
                validity_seconds=600, now):
    """Return an S3 SigV4 presigned GET URL for the object."""
    moment = now.astimezone(UTC) if isinstance(now, datetime) else datetime.fromtimestamp(now, UTC)
    amz_date = _amz_date(moment)
    date_stamp = amz_date[:8]
    scope = f"{date_stamp}/{REGION}/s3/aws4_request"
    host = _host(bucket, endpoint)
    params = {
        "X-Amz-Algorithm": ALGORITHM,
        "X-Amz-Credential": f"{access_key_id}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(int(validity_seconds)),
        "X-Amz-SignedHeaders": "host",
    }
    if session_token:
        params["X-Amz-Security-Token"] = session_token
    query = "&".join(f"{quote(name, safe='-_.~')}={quote(value, safe='-_.~')}"
                     for name, value in sorted(params.items()))
    canonical_request = "\n".join(("GET", _canonical_uri(key), query, f"host:{host}", "", "host",
                                   "UNSIGNED-PAYLOAD"))
    string_to_sign = "\n".join((ALGORITHM, amz_date, scope,
                                hashlib.sha256(canonical_request.encode()).hexdigest()))
    signature = hmac.new(_signing_key(secret_key, date_stamp), string_to_sign.encode(),
                         hashlib.sha256).hexdigest()
    return f"https://{host}{_canonical_uri(key)}?{query}&X-Amz-Signature={signature}"


def signed_head(*, bucket, endpoint, key, access_key_id, secret_key, session_token=None, now):
    """Return (url, headers) for a SigV4-signed HEAD request."""
    moment = now.astimezone(UTC) if isinstance(now, datetime) else datetime.fromtimestamp(now, UTC)
    amz_date = _amz_date(moment)
    date_stamp = amz_date[:8]
    scope = f"{date_stamp}/{REGION}/s3/aws4_request"
    host = _host(bucket, endpoint)
    uri = _canonical_uri(key)
    headers = {"host": host, "x-amz-content-sha256": EMPTY_SHA256, "x-amz-date": amz_date}
    if session_token:
        headers["x-amz-security-token"] = session_token
    names = sorted(headers)
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in names)
    signed_headers = ";".join(names)
    canonical_request = "\n".join(("HEAD", uri, "", canonical_headers.rstrip("\n"), signed_headers, EMPTY_SHA256))
    string_to_sign = "\n".join((ALGORITHM, amz_date, scope,
                                hashlib.sha256(canonical_request.encode()).hexdigest()))
    signature = hmac.new(_signing_key(secret_key, date_stamp), string_to_sign.encode(),
                         hashlib.sha256).hexdigest()
    request_headers = {
        "Host": host,
        "x-amz-content-sha256": EMPTY_SHA256,
        "x-amz-date": amz_date,
        "Authorization": f"{ALGORITHM} Credential={access_key_id}/{scope}, "
                         f"SignedHeaders={signed_headers}, Signature={signature}",
    }
    if session_token:
        request_headers["x-amz-security-token"] = session_token
    return f"https://{host}{uri}", request_headers


def _https(method, url, headers):
    from urllib.request import Request, urlopen
    try:
        with urlopen(Request(url, headers=headers, method=method), timeout=3) as response:
            return response.status, response.read()
    except Exception as error:
        status = getattr(error, "code", None)
        if isinstance(status, int):
            return status, b""
        raise


class OssAvatars:
    def __init__(self, *, bucket, endpoint, access_key_id, secret_key, role_arn, transport=_https,
                 clock=None, nonce=None):
        self._bucket = bucket
        self._endpoint = endpoint  # Preserve the STS response for legacy clients. Signing normalizes the host.
        self._access_key_id = access_key_id
        self._secret_key = secret_key
        self._role_arn = role_arn
        self._transport = transport
        self._clock = clock or (lambda: datetime.now(UTC))
        self._nonce = nonce or (lambda: uuid4().hex)

    def sign(self, key, validity_seconds):
        return presign_get(bucket=self._bucket, endpoint=self._endpoint, key=key,
                           access_key_id=self._access_key_id, secret_key=self._secret_key,
                           validity_seconds=validity_seconds, now=self._clock())

    def exists(self, key):
        url, headers = signed_head(bucket=self._bucket, endpoint=self._endpoint, key=key,
                                   access_key_id=self._access_key_id, secret_key=self._secret_key,
                                   now=self._clock())
        try:
            status, _ = self._transport("HEAD", url, headers)
        except (URLError, TimeoutError, OSError):
            raise ObjectStorageError("OSS object lookup failed") from None
        if status == 404:
            return False
        if status != 200:
            raise ObjectStorageError("OSS object lookup failed")
        return True

    def upload_credentials(self, key):
        parameters = {
            "Action": "AssumeRole", "Version": "2015-04-01", "Format": "JSON",
            "AccessKeyId": self._access_key_id, "SignatureMethod": "HMAC-SHA1", "SignatureVersion": "1.0",
            "SignatureNonce": self._nonce(), "Timestamp": self._clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "RoleArn": self._role_arn, "RoleSessionName": "roleSessionName-" + self._nonce(),
            "DurationSeconds": "10800",
        }
        canonical = urlencode(sorted(parameters.items()), quote_via=quote, safe="~")
        value = "GET&%2F&" + quote(canonical, safe="~")
        parameters["Signature"] = _signature(self._secret_key + "&", value)
        url = "https://sts.cn-beijing.aliyuncs.com/?" + urlencode(parameters, quote_via=quote, safe="~")
        try:
            status, body = self._transport("GET", url, {})
        except (URLError, TimeoutError, OSError):
            # Match the legacy caught STS ClientException -> null -> business error34 path.
            return None
        if status != 200:
            return None
        try:
            credentials = json.loads(body)["Credentials"]
            return UploadCredentials(self._bucket, key, self._endpoint, credentials["AccessKeyId"],
                                     credentials["AccessKeySecret"], credentials["SecurityToken"],
                                     credentials["Expiration"])
        except (ValueError, TypeError, KeyError):
            raise ObjectStorageError("STS credential response is invalid") from None
