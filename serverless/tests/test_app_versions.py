from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient
from test_backend_viewing_routing import build
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.app_version_application import CHECK, PUBLISH


def client(database, **options):
    return TestClient(create_user_asgi(build(lambda: database, **options)))


@pytest.mark.parametrize(("version", "force", "expected"), [
    (None, True, (False, False)), (10, True, (False, False)), (11, True, (False, False)),
    (5, False, (True, False)), (4, False, (True, True)), (8, True, (True, True)),
])
def test_platform_release_decision(version, force, expected):
    database = Mock()
    releases = database.get_collection("appVersion")
    fields = dict(versionCode=10, versionName="2.0", versionInfo="notes", downloadUrl="https://example.invalid/a")
    releases.find_one.return_value = dict(fields, minSupportedVersionCode=5, isForceUpdate=force)
    params = {"platform": "ios"}
    if version is not None:
        params["versionCode"] = version
    with client(database, app_version_admin_key="") as http:
        result = http.get(CHECK, params=params).json()
    releases.find_one.assert_called_once_with({"platform": "ios"}, sort=[("versionCode", -1)])
    assert result == {"code": 0, "message": "success",
                      "data": dict(fields, hasUpdate=expected[0], isForceUpdate=expected[1])}


def test_empty_platform_history():
    database = Mock()
    database.get_collection.return_value.find_one.return_value = None
    with client(database, app_version_admin_key="") as http:
        data = http.get(CHECK, params={"platform": "android"}).json()["data"]
    assert data == dict(hasUpdate=False, isForceUpdate=None, versionCode=None, versionName=None,
                        versionInfo=None, downloadUrl=None)


@pytest.mark.parametrize(("configured", "headers", "message"), [
    ("", {}, "管理接口未配置密钥"), ("fixture", {}, "鉴权失败"),
    ("fixture", {"token": "fixture", "X-Admin-Api-Key": "wrong"}, "鉴权失败"),
])
def test_unauthorized_publish_precedes_binding_and_storage(configured, headers, message):
    database = Mock()
    with client(database, app_version_admin_key=configured) as http:
        response = http.post(PUBLISH, params={"X-Admin-Api-Key": "fixture"}, headers=headers, content=b"{")
    assert response.status_code == 403
    assert response.json() == {"code": 403, "message": message}
    assert not database.mock_calls


def test_publish_stamps_release_and_journals_without_key():
    database = Mock()
    releases, journal = Mock(), Mock()
    database.get_collection.side_effect = {"appVersion": releases, "requestLog": journal}.__getitem__
    releases.insert_one.return_value.inserted_id = "generated"
    fields = dict(platform="android", versionCode=7, versionName="1.7", versionInfo="notes",
                  downloadUrl="https://example.invalid/app.apk", isForceUpdate=True, minSupportedVersionCode=3)
    with client(database, app_version_admin_key="fixture") as http:
        response = http.post(PUBLISH, headers={"x-admin-api-key": "fixture"},
                             json=dict(fields, id="forged", createTime="forged", updateTime="forged")).json()
    row, = releases.insert_one.call_args.args
    now = row["createTime"]
    assert row == dict(fields, createTime=now, updateTime=now)
    timestamp = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    assert response["data"] == dict(fields, id="generated", createTime=timestamp, updateTime=timestamp)
    log, = journal.insert_one.call_args.args
    assert log["requestPath"] == PUBLISH
    assert "x-admin-api-key" not in {key.lower() for key in log["request"]["headerMap"]}


def test_routes_default_off():
    with client(Mock()) as http:
        assert http.get(CHECK).status_code == http.post(PUBLISH).status_code == 404


def test_latest_release_per_platform_in_mongo(isolated_database):
    with client(isolated_database, app_version_admin_key="fixture") as http:
        for platform, version in (("android", 10), ("ios", 20), ("android", 6)):
            saved = http.post(PUBLISH, json={"platform": platform, "versionCode": version},
                              headers={"X-Admin-Api-Key": "fixture"}).json()
            assert saved["code"] == 0
        for platform, expected in (("android", 10), ("ios", 20)):
            data = http.get(CHECK, params={"platform": platform, "versionCode": 7}).json()["data"]
            assert data["versionCode"] == expected
            assert data["hasUpdate"] is True
