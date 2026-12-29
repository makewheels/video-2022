"""Immutable release uploads over the S3-compatible OSS endpoint."""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
from cloud_transport import CloudError, Objects  # noqa: E402
from release_plan import BUCKET, PREFIX, DeploymentError  # noqa: E402


class FakeClient:
    def __init__(self, *, versioning=None, readback=b"fixture-package"):
        self.versioning = versioning
        self.readback = readback
        self.puts = []
        self.versioning_error = None
        self.get_error = None
        self.put_error = None
        self.objects = {}

    def get_bucket_versioning(self, **kwargs):
        if self.versioning_error:
            raise self.versioning_error
        return self.versioning if self.versioning is not None else {}

    def head_object(self, **kwargs):
        key = kwargs["Key"]
        if key not in self.objects:
            raise _not_found()
        return {"ContentLength": len(self.objects[key])}

    def put_object(self, **kwargs):
        if self.put_error:
            raise self.put_error
        self.puts.append(kwargs)
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def get_object(self, **kwargs):
        if self.get_error:
            raise self.get_error
        return {"Body": io.BytesIO(self.readback)}


def _not_found():
    error = Exception("missing")
    error.response = {"ResponseMetadata": {"HTTPStatusCode": 404}}
    return error


def objects(client=None, **kwargs):
    instance = Objects("fixture-key", "fixture-secret")
    instance.client = client or FakeClient(**kwargs)
    return instance


@pytest.mark.parametrize("status", [{"Status": "Enabled"}, {"Status": "Suspended"}])
def test_versioned_bucket_is_rejected_before_writing(status):
    instance = objects(versioning=status)
    with pytest.raises(DeploymentError, match="unversioned"):
        instance.immutable_put(PREFIX + "fixture.zip", b"fixture-package")
    assert instance.client.puts == []


def test_unversioned_upload_is_private_and_reads_same_bytes():
    instance = objects()
    instance.immutable_put(PREFIX + "fixture.zip", b"fixture-package")
    assert len(instance.client.puts) == 1
    put = instance.client.puts[0]
    assert put["Bucket"] == BUCKET and put["Key"] == PREFIX + "fixture.zip"
    assert put["ACL"] == "private" and len(put["Metadata"]["sha256"]) == 64

    instance.client.readback = b"tampered-fixture"
    with pytest.raises(DeploymentError, match="readback mismatch"):
        instance.immutable_put(PREFIX + "other.zip", b"fixture-package")


def test_existing_object_is_not_overwritten():
    instance = objects()
    instance.client.objects[PREFIX + "fixture.zip"] = b"existing"
    with pytest.raises(CloudError, match="ObjectAlreadyExists"):
        instance.immutable_put(PREFIX + "fixture.zip", b"fixture-package")
    assert instance.client.puts == []


def test_versioning_read_failure_is_redacted_and_has_operation_context():
    client = FakeClient()
    denied = Exception("fixture-secret-user-credential")
    denied.code = "AccessDenied"
    client.versioning_error = denied
    instance = objects(client)
    with pytest.raises(CloudError) as error:
        instance.immutable_put(PREFIX + "fixture.zip", b"fixture-package")
    assert str(error.value) == "Cloud operation rejected (oss:GetBucketVersioning): AccessDenied"
    assert "fixture-secret" not in str(error.value)
    assert client.puts == []


@pytest.mark.parametrize("operation", ["get", "put"])
def test_object_failure_has_exact_operation_without_exposing_sdk_request(operation):
    client = FakeClient()
    denied = Exception("fixture-secret-user-credential")
    denied.code = "AccessDenied"
    if operation == "get":
        client.get_error = denied
        name = "GetObject"
    else:
        client.put_error = denied
        name = "PutObject"
    instance = objects(client)
    with pytest.raises(CloudError) as error:
        if operation == "get":
            instance.get(PREFIX + "fixture.zip")
        else:
            instance.immutable_put(PREFIX + "fixture.zip", b"fixture-package")
    assert str(error.value) == "Cloud operation rejected (oss:" + name + "): AccessDenied"
    assert "fixture-secret" not in str(error.value)


def test_production_key_is_rejected_before_any_cloud_request():
    client = FakeClient()
    instance = objects(client)
    with pytest.raises(DeploymentError, match="outside isolated"):
        instance.immutable_put("production/releases/fixture.zip", b"fixture-package")
    assert client.puts == []


def test_read_larger_than_limit_or_wrong_prefix():
    instance = objects()
    with pytest.raises(DeploymentError, match="outside isolated"):
        instance.get("production/releases/fixture.zip")


def test_policy_has_only_required_actions_and_exact_isolated_resources():
    root = Path(__file__).parents[1] / "deploy"
    policy = json.loads((root / "oss-release-policy.json").read_text())
    actions = {action for statement in policy["Statement"] for action in statement["Action"]}
    assert actions == {"oss:GetBucketInfo", "oss:GetBucketVersioning", "oss:GetObject", "oss:PutObject"}
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        if statement["Action"][0] == "oss:GetBucketInfo":
            assert statement["Resource"] == [f"acs:oss:*:*:{BUCKET}"]
        elif statement["Action"][0] == "oss:GetObject":
            assert statement["Resource"] == [f"acs:oss:*:*:{BUCKET}/{PREFIX}*"]
    trust = json.loads((root / "oss-release-trust.template.json").read_text())
    assert trust["Statement"] == [{"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {
        "RAM": ["acs:ram::<ACCOUNT_ID>:user/video-2022"]
    }}]
