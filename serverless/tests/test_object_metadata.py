from types import SimpleNamespace

import pytest
from oss2.exceptions import ServerError
from oss2.models import HeadObjectResult
from requests.structures import CaseInsensitiveDict
from starlette.testclient import TestClient
from test_file_uploads import backend

from video_serverless.adapters.oss_object_metadata import OssObjectMetadata
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.object_metadata_application import METADATA_PATH


class Collection:
    def __init__(self, record):
        self.record = record

    def find_one(self, query, **kwargs):
        return self.record if all(self.record.get(k) == v for k, v in query.items()) else None


class Bucket:
    def __init__(self):
        self.calls = []

    def head_object(self, key):
        self.calls.append(key)
        if key.endswith("/missing"):
            raise ServerError(404, {}, b"", {})
        headers = CaseInsensitiveDict({"content-length": str(len(self.calls)), "etag": '"abc"',
                                       "content-type": "video/mp4", "last-modified": "Thu, 01 Jan 1970 00:00:01 GMT"})
        return HeadObjectResult(SimpleNamespace(status=200, request_id="test", headers=headers))


@pytest.fixture
def endpoint():
    bucket = Bucket()
    db = SimpleNamespace(user=Collection({"_id": "owner", "token": "test-token"}),
                         video=Collection({"_id": "v", "uploaderId": "owner"}))
    db.get_collection = lambda name, **kwargs: getattr(db, name)
    app = backend(db, object_metadata=OssObjectMetadata(bucket))
    with TestClient(create_user_asgi(app)) as client:
        yield client, db, bucket


def test_metadata_is_optional():
    with TestClient(create_user_asgi(backend(None))) as client:
        assert client.get(METADATA_PATH).status_code == 404


def test_reads_current_headers_without_writes(endpoint):
    client, _, bucket = endpoint
    key = "videos/owner/202612/v/raw/file.mp4"
    for size in (1, 2):
        response = client.get(METADATA_PATH, params={"key": key}, headers={"token": "test-token"})
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"code": 0, "message": "success", "data": {
            "size": size, "etag": "abc", "contentType": "video/mp4", "lastModified": 1000}}
    assert bucket.calls == [key, key]


@pytest.mark.parametrize(("key", "owner", "code", "calls"), [
    ("videos/owner/202612/v/missing", "owner", 31, 1),
    ("videos/other/202612/v/raw", "owner", 33, 0),
    ("videos/owner/202612/v/raw", "other", 23, 0),
    ("videos/owner/202612/absent/raw", "owner", 22, 0),
    ("videos/owner/202612/v/../../other", "owner", 31, 0),
])
def test_denials(endpoint, key, owner, code, calls):
    client, db, bucket = endpoint
    db.video.record["uploaderId"] = owner
    assert client.get(METADATA_PATH, params={"key": key}).status_code == 401
    result = client.get(METADATA_PATH, params={"key": key}, headers={"token": "test-token"}).json()
    assert result["code"] == code and result["data"] is None
    assert len(bucket.calls) == calls
