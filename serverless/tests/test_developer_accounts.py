import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Lock

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from video_serverless.adapters.developer_tokens import AccountTokens
from video_serverless.adapters.mongo_developer_accounts import MongoDeveloperAccounts
from video_serverless.business.developer_accounts import DeveloperAccounts
from video_serverless.developer_application import DeveloperApplication, build_developer_application
from video_serverless.http import Request

FIXTURES = Path(__file__).resolve().parents[1] / "contracts/developer-auth"
REGISTER, LOGIN, ME = (row for row in json.loads((FIXTURES / "developer-account.json").read_text())
                       if row["path"] in {"/developer/register", "/developer/login", "/developer/me"})
NOW = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
IDENTITY = LOGIN["success"]["precondition"]["id"]


class Collection:
    def __init__(self):
        self.docs = []
        self.lock = Lock()

    def get_collection(self, name, **options):
        assert name == "developer" and options["codec_options"].tz_aware
        return self

    def create_index(self, field, *, unique, name):
        assert field == "email" and unique

    def find_one(self, query, **options):
        with self.lock:
            return next((doc for doc in self.docs if all(doc.get(k) == v for k, v in query.items())), None)

    def insert_one(self, doc):
        with self.lock:
            if any(d["email"] == doc["email"] for d in self.docs):
                raise DuplicateKeyError("duplicate")
            self.docs.append(doc)


def application(collection, bcrypt=None, new_id=lambda: IDENTITY):
    accounts = DeveloperAccounts(MongoDeveloperAccounts(collection), AccountTokens(b"m046-fixture-only"),
                                bcrypt, lambda: NOW, new_id)
    return DeveloperApplication(accounts)


def seed(collection):
    fields = LOGIN["success"]["precondition"].copy()
    fields["_id"] = fields.pop("id")
    collection.insert_one(dict(fields, createTime=NOW, company=ME["success"]["response"]["body"]["data"]["company"]))


def dispatch(app, row, case):
    req = case["request"]
    return app.dispatch(Request(row["method"], row["path"], headers=req.get("headers", {}),
                                body=json.dumps(req.get("json")).encode()))


@pytest.mark.parametrize("row", [REGISTER, LOGIN, ME], ids=["register", "login", "me"])
@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_contract(row, outcome):
    collection = Collection()
    if (row is REGISTER and outcome == "failure") or (row is not REGISTER and outcome == "success"):
        seed(collection)
    bcrypt = pytest.importorskip("bcrypt") if row is not ME and outcome == "success" else None
    response = dispatch(application(collection, bcrypt), row, row[outcome])
    expected = row[outcome]["response"]
    assert response.status == expected["status"]
    assert json.loads(response.body) == expected["body"]
    if row is REGISTER and outcome == "success":
        assert collection.docs[0]["passwordHash"].startswith("$2a$10$")
        assert "password" not in collection.docs[0]


def test_concurrent_registration():
    bcrypt = pytest.importorskip("bcrypt")
    collection = Collection()
    barrier = Barrier(2)

    def new_id():
        barrier.wait(timeout=10)  # Both registrations have already passed their email lookup.
        return str(ObjectId())

    def register(_):
        app = application(collection, bcrypt, new_id)
        return json.loads(dispatch(app, REGISTER, REGISTER["success"]).body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(register, range(2)))
    assert sorted(reply["code"] for reply in replies) == [0, 1]
    assert len(collection.docs) == 1
    winner = next(r for r in replies if r["code"] == 0)
    reader = application(collection)
    req = Request("GET", ME["path"], {"Authorization": "Bearer " + winner["data"]["token"]})
    assert json.loads(reader.dispatch(req).body)["data"]["id"] == winner["data"]["developerId"]


def test_me_rejects_expiry_and_bad_signature_and_reports_missing_account():
    collection = Collection()
    app = application(collection)
    case = ME["success"]
    assert json.loads(dispatch(app, ME, case).body)["message"] == "Developer not found"
    expired = DeveloperApplication(replace(app.accounts, clock=lambda: NOW + timedelta(days=2)))
    wrong_key = DeveloperApplication(replace(app.accounts, tokens=AccountTokens(b"different")))
    for invalid in (expired, wrong_key):
        assert json.loads(dispatch(invalid, ME, case).body) == ME["failure"]["response"]["body"]


def test_disabled_and_unowned_routes():
    assert build_developer_application() is None
    app = application(Collection())
    for row in json.loads((FIXTURES / "legacy-app.json").read_text()):
        assert dispatch(app, row, row["success"]).status == 404


def test_login_checks_status_before_password():
    collection = Collection()
    seed(collection)
    collection.docs[0]["status"] = "suspended"
    response = dispatch(application(collection), LOGIN, LOGIN["success"])
    assert json.loads(response.body) == LOGIN["failure"]["response"]["body"]


def test_wrong_password_and_invalid_field():
    collection = Collection()
    seed(collection)
    bcrypt = pytest.importorskip("bcrypt")
    for password in ("incorrect", {}):
        fields = dict(LOGIN["success"]["request"]["json"], password=password)
        response = dispatch(application(collection, bcrypt), LOGIN, {"request": {"json": fields}})
        assert json.loads(response.body) == LOGIN["failure"]["response"]["body"]
