import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError

from video_serverless.developer_application import build_developer_application
from video_serverless.http import Request

FIXTURES = Path(__file__).resolve().parents[1] / "contracts/developer-auth"
LEGACY = json.loads((FIXTURES / "legacy-app.json").read_text())[:5]
OAUTH = json.loads((FIXTURES / "developer-account.json").read_text())[3:10]
NOW = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)


class Collection:
    def __init__(self):
        self.docs = []
        self.new_id = ObjectId
        self.fail_reads = False

    def create_index(self, *args, **kwargs):
        pass

    def find(self, query, projection=None):
        if self.fail_reads:
            raise PyMongoError()
        return [d for d in self.docs if all(
            d.get(k) in v["$in"] if isinstance(v, dict) else d.get(k) == v for k, v in query.items()
        )]

    def find_one(self, query, **kwargs):
        return next(iter(self.find(query)), None)

    def insert_one(self, doc):
        self.docs.append(dict(doc, _id=self.new_id()))
        return SimpleNamespace(inserted_id=self.docs[-1]["_id"])

    def find_one_and_update(self, query, changes, *, return_document):
        assert return_document
        record = self.find_one(query)
        if record:
            record.update(changes["$set"])
        return record

    def delete_one(self, query):
        record = self.find_one(query)
        if record:
            self.docs.remove(record)
        return SimpleNamespace(deleted_count=int(bool(record)))

    def count_documents(self, query):
        return len(self.find(query))


class Database(dict):
    def __missing__(self, key):
        self[key] = Collection()
        return self[key]

    def get_collection(self, name, **options):
        return self[name]


def call(app, row, outcome="success", **overrides):
    fields = dict(row[outcome]["request"], **overrides)
    path = row["path"].format(**fields.get("path", {}))
    body = json.dumps(fields["json"]).encode() if "json" in fields else b""
    return app.dispatch(Request(row["method"], path, fields.get("headers", {}), body=body))


def prepare(row):
    db = Database()
    app = build_developer_application(enabled=True, apps_enabled=True, database_provider=lambda: db,
                                      jwt_secret="m046-fixture-only")
    app.accounts = replace(app.accounts, clock=lambda: NOW)
    db["user"].docs.append({"_id": "user-example", "token": "fixture-user-token"})
    legacy = row in LEGACY
    create = LEGACY[0] if legacy else OAUTH[0]
    example = create["success"]["response"]["body"]["data"]
    db["developerApp" if legacy else "oAuthApp"].new_id = lambda: example["id" if legacy else "appId"]
    ids = [example["appId"]] if legacy else [example["clientId"], example["clientSecret"]]
    secrets = [example["appSecret"], example["webhookSecret"]] if legacy else []
    apps = replace(app.app_routes.apps, clock=lambda: NOW, uuid=iter(ids).__next__, secret=iter(secrets).__next__)
    app.app_routes = replace(app.app_routes, apps=apps)
    if row not in (create, OAUTH[3]):
        assert json.loads(call(app, create).body)["code"] == 0
    if row is OAUTH[6]:
        target = row["success"]["request"]["path"]
        db["webhookConfig"].docs.append(dict(_id=target["webhookId"], appId=target["appId"]))
    if row is OAUTH[5]:
        hook = row["success"]["response"]["body"]["data"]
        db["webhookConfig"].new_id = lambda: hook["id"]
        app.app_routes = replace(app.app_routes, apps=replace(apps, uuid=lambda: hook["secret"]))
    if row is LEGACY[4]:
        value = row["success"]["response"]["body"]["data"]["appSecret"]
        app.app_routes = replace(app.app_routes, apps=replace(apps, secret=lambda: value))
    return app, db


@pytest.mark.parametrize("row", LEGACY + OAUTH, ids=lambda r: r["source"])
@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_app_contract(row, outcome):
    app, db = prepare(row)
    db["developerApp"].fail_reads = row is LEGACY[1] and outcome == "failure"
    before = db["webhookConfig"].docs.copy()
    response = call(app, row, outcome)
    if row is OAUTH[6]:
        assert db["webhookConfig"].docs == ([] if outcome == "success" else before)
    expected = row[outcome]["response"]
    assert response.status == expected["status"]
    assert json.loads(response.body) == expected["body"]
    if row is OAUTH[5] and outcome == "failure":
        assert not db["webhookConfig"].docs


def test_rotation_and_identity_boundaries():
    app, db = prepare(LEGACY[4])
    before = json.loads(call(app, LEGACY[1]).body)["data"][0]
    bearer = OAUTH[1]["success"]["request"]["headers"]
    db["user"].docs.append({"_id": "another", "token": "another-token"})
    for row in LEGACY[2:]:
        for headers in (bearer, {"token": "another-token"}):
            assert json.loads(call(app, row, headers=headers).body)["code"] == 1
    assert json.loads(call(app, LEGACY[1], headers=bearer).body)["data"] == []
    assert json.loads(call(app, OAUTH[1], headers=LEGACY[1]["success"]["request"]["headers"]).body)["code"] == 1
    after = json.loads(call(app, LEGACY[4]).body)["data"]
    assert json.loads(call(app, LEGACY[1]).body)["data"] == [after]
    stored = app.app_routes.apps.legacy.by_app_id(before["appId"])
    assert stored["appSecret"] == after["appSecret"] != before["appSecret"]
    assert stored["webhookSecret"] == before["webhookSecret"]
    assert before["appSecret"] not in stored.values()


def test_oauth_storage_owner_and_stats():
    app, db = prepare(OAUTH[1])
    doc = db["oAuthApp"].docs[0]
    secret = OAUTH[0]["success"]["response"]["body"]["data"]["clientSecret"]
    assert secret not in doc.values()
    assert app.accounts.bcrypt.checkpw(secret.encode(), doc["clientSecretHash"].encode())
    db["webhookConfig"].docs.extend([{"_id": "hook", "appId": doc["_id"]}, {"_id": "other", "appId": "foreign"}])
    db["webhookDelivery"].docs.extend([{"webhookConfigId": "hook"}, {"webhookConfigId": "other"}])
    db["rateLimitRecord"].docs.extend([{"appId": doc["_id"], "totalRequests": 4}, {"appId": "foreign",
                                                                                  "totalRequests": 9}])
    assert json.loads(call(app, OAUTH[3]).body)["data"] == dict(appCount=1, webhookCount=1, totalApiRequests=4,
                                                                webhookDeliveryCount=1)
    doc["developerId"] = "foreign"
    assert json.loads(call(app, OAUTH[2]).body)["code"] == 1
    assert db["oAuthApp"].docs == [doc]


def test_console_hooks_scope_and_dates():
    row = OAUTH[4]
    app, db = prepare(row)
    key = ObjectId()
    db["oAuthApp"].docs[0]["_id"] = key
    db["webhookConfig"].docs.extend([
        dict(_id="other", appId="another", secret="private"),
        dict(_id="mine", appId=str(key), createTime=NOW, status="active", internal="hidden"),
    ])
    response = call(app, row, path={"appId": str(key).upper()})
    assert response.status == 200
    assert json.loads(response.body) == dict(code=0, message="success", data=[
        dict(id="mine", appId=str(key), status="active", url=None, events=None, secret=None,
             createTime="2024-01-02T03:04:05.000Z", updateTime=None)
    ])


@pytest.mark.parametrize("case", ["foreign", "missing", "invalid"])
@pytest.mark.parametrize("row", OAUTH[4:])
def test_console_hooks_denied_before_config_read(case, row):
    app, db = prepare(row)
    before = db["webhookConfig"].docs.copy()
    db["webhookConfig"].fail_reads = True
    headers = row["success"]["request"]["headers"]
    if case == "foreign":
        db["oAuthApp"].docs[0]["developerId"] = "another"
    elif case == "missing":
        db["oAuthApp"].docs = []
    else:
        headers = {"Authorization": "Bearer invalid"}
    response = call(app, row, headers=headers)
    assert response.status == 200
    assert json.loads(response.body) == row["failure"]["response"]["body"]
    assert db["webhookConfig"].docs == before


def test_console_create_hook_uses_owned_id_and_server_fields():
    row = OAUTH[5]
    app, db = prepare(row)
    key = ObjectId("abcdef0123456789abcdef01")
    db["oAuthApp"].docs[0]["_id"] = key
    body = dict(row["success"]["request"]["json"], id="fake", _id="fake", appId="other",
                secret="fake", status="disabled", createTime="fake", updateTime="fake", internal=True)
    response = call(app, row, path={"appId": str(key).upper()}, json=body)
    expected = dict(row["success"]["response"]["body"]["data"], appId=str(key))
    assert response.status == 200
    assert json.loads(response.body)["data"] == expected
    identifier = expected.pop("id")
    assert db["webhookConfig"].docs == [dict(expected, _id=identifier, createTime=NOW, updateTime=NOW)]
    assert "webhookDelivery" not in db


@pytest.mark.parametrize("post", [None, pytest.fail])
def test_console_hooks_require_apps_enabled(post):
    db = Database()
    app = build_developer_application(enabled=True, database_provider=lambda: db,
                                      jwt_secret="fixture", webhook_post=post)
    assert call(app, OAUTH[4]).status == 404
    assert call(app, OAUTH[5]).status == 404
    assert call(app, OAUTH[6]).status == 404
    assert not db["webhookConfig"].docs


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_console_hooks_preview(monkeypatch, method):
    from video_serverless import backend_scf

    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    path = "/developer/apps/example/webhooks" + ("/hook" if method == "DELETE" else "")
    event = dict(httpMethod=method, path=path,
                 headers={"Host": "serverless.oneclick.video"})
    assert backend_scf.main_handler(event)["statusCode"] == 403


def test_console_hooks_read_failure():
    app, db = prepare(OAUTH[4])
    db["webhookConfig"].fail_reads = True
    response = call(app, OAUTH[4])
    assert response.status == 200
    assert json.loads(response.body) == dict(code=1, message="未知错误", data=None)


def test_console_delete_hook_scope_and_replay():
    row = OAUTH[6]
    app, db = prepare(row)
    key = ObjectId("abcdef0123456789abcdef01")
    db["oAuthApp"].docs[0]["_id"] = key
    target = ObjectId()
    hooks = db["webhookConfig"].docs
    hooks.append(dict(_id="sibling", appId=str(key)))
    survivors = hooks.copy()
    hooks.append(dict(_id=target, appId=str(key)))

    def delete(identifier):
        response = call(app, row, path=dict(appId=str(key).upper(), webhookId=identifier))
        assert response.status == 200
        assert hooks == survivors
        return json.loads(response.body)

    assert delete(str(target)) == row["success"]["response"]["body"]
    for identifier in (str(target), "hook-example", "missing"):
        assert delete(identifier) == dict(code=1, message="Webhook not found", data=None)
