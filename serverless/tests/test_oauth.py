import base64
import json
from datetime import timedelta
from itertools import count
from urllib.parse import urlencode

import pytest
from test_developer_apps import FIXTURES, NOW, Database

from video_serverless.business.oauth import OAuthIdentityError
from video_serverless.developer_application import DeveloperApplication, build_developer_application
from video_serverless.http import Request

TOKEN, REVOKE = json.loads((FIXTURES / "oauth.json").read_text())
FORM = TOKEN["success"]["request"]["form"]


@pytest.fixture
def setup():
    import bcrypt

    db = Database()
    app = build_developer_application(enabled=True, oauth_enabled=True, jwt_secret="fixture-only",
                                     database_provider=lambda: db)
    db["oAuthApp"].insert_one(dict(clientId=FORM["client_id"], status="active", scopes=["video:read"],
                                  clientSecretHash=bcrypt.hashpw(FORM["client_secret"].encode(),
                                                                bcrypt.gensalt(4)).decode()))
    numbers = count(1)
    ticks = count()
    app.oauth.new_token = lambda: str(next(numbers)) * 32
    app.oauth.clock = lambda: NOW + timedelta(milliseconds=next(ticks))
    return app, db


def sample(app, row, name):
    case = row[name]
    request = Request(row["method"], row["path"], {"Content-Type": "application/x-www-form-urlencoded"},
                      body=urlencode(case["request"]["form"]).encode())
    result = app.dispatch(request)
    assert result.status == case["response"]["status"]
    assert json.loads(result.body) == case["response"]["body"]


def test_exchange_and_rotation_contract(setup):
    app, db = setup
    for name in ("success", "failure", "credentialFailure", "refreshSuccess", "refreshFailure"):
        sample(app, TOKEN, name)
    doc, = db["oAuthToken"].docs
    assert doc["appId"] == str(db["oAuthApp"].docs[0]["_id"])
    assert doc["userId"] is None and doc["scopes"] == ["video:read"]
    assert doc["expiresAt"] - doc["createTime"] == timedelta(hours=2)
    assert app.oauth.validate_access_token("1" * 32) is None


def test_revoke_contract(setup):
    app, db = setup
    sample(app, TOKEN, "success")
    sample(app, REVOKE, "success")
    assert not db["oAuthToken"].docs
    sample(app, REVOKE, "success")
    sample(app, REVOKE, "failure")


def test_basic_and_identity(setup):
    app, db = setup
    basic = base64.b64encode((FORM["client_id"] + ":" + FORM["client_secret"]).encode()).decode()
    response = app.dispatch(Request("POST", TOKEN["path"], {"Authorization": "Basic " + basic},
                                    dict(FORM, client_secret="wrong", scope="ignored")))
    assert json.loads(response.body)["code"] == 0
    token, = db["oAuthToken"].docs
    bearer = "Bearer " + token["accessToken"]
    app.oauth.clock = lambda: token["expiresAt"]
    assert app.oauth.identity(bearer)["scopes"] == ["video:read"]
    db["oAuthApp"].docs[0]["status"] = "disabled"
    with pytest.raises(OAuthIdentityError) as error:
        app.oauth.identity(bearer)
    assert error.value.status == 403
    app.oauth.clock = lambda: NOW + timedelta(days=1)
    with pytest.raises(OAuthIdentityError) as error:
        app.oauth.identity(bearer)
    assert error.value.status == 401
    assert app.oauth.refresh(token["refreshToken"])["scope"] == "video:read"


def test_default_off():
    assert DeveloperApplication(None).dispatch(Request("POST", TOKEN["path"])).status == 404


@pytest.mark.parametrize(("params", "header", "message"), [
    ({}, "", "未知错误"),
    ({"grant_type": "client_credentials"}, "", "client_id and client_secret are required"),
    ({"grant_type": "refresh_token"}, "", "refresh_token is required"),
    (FORM, "Basic %", "未知错误"),
    (dict(FORM, client_id="absent"), "", "Invalid client credentials"),
])
def test_parameter_errors(setup, params, header, message):
    app, _ = setup
    result = app.dispatch(Request("POST", TOKEN["path"], {"Authorization": header}, params))
    assert result.status == 200
    assert json.loads(result.body) == dict(code=1, message=message, data=None)


def test_rotation_and_revocation_across_mongo_clients():
    import shutil
    import socket
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from tempfile import TemporaryDirectory
    from threading import Barrier

    from pymongo import MongoClient

    binary = shutil.which("mongod")
    if binary is None:
        pytest.skip("mongod unavailable")

    def post(app, path, form):
        request = Request("POST", path, {"Content-Type": "application/x-www-form-urlencoded"},
                          body=urlencode(form).encode())
        response = app.dispatch(request)
        assert response.status == 200
        return json.loads(response.body)

    with TemporaryDirectory(prefix="oauth-mongo-") as directory, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        process = subprocess.Popen([binary, "--dbpath", directory, "--port", str(port),
                                    "--bind_ip", "127.0.0.1", "--nounixsocket"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with MongoClient(port=port, serverSelectionTimeoutMS=10000) as first, MongoClient(port=port) as second:
                apps = [build_developer_application(enabled=True, oauth_enabled=True, jwt_secret="fixture-only",
                                                    database_provider=lambda c=c: c.oauth_test)
                        for c in (first, second)]
                tokens = first.oauth_test.oAuthToken
                tokens.insert_one(dict(accessToken="old-access", refreshToken="old-refresh", appId="app",
                                       userId="user", scopes=["video:read"], expiresAt=NOW))
                refresh = dict(grant_type="refresh_token", refresh_token="old-refresh")
                failure = TOKEN["refreshFailure"]["response"]["body"]

                # A rejected Mongo write must leave the original pair usable for a retry.
                tokens.insert_one(dict(accessToken="collision", refreshToken="unrelated"))
                factory = apps[0].oauth.new_token
                apps[0].oauth.new_token = lambda: "collision"
                assert post(apps[0], TOKEN["path"], refresh) == failure
                apps[0].oauth.new_token = factory
                assert tokens.count_documents(dict(accessToken="old-access", refreshToken="old-refresh")) == 1

                barrier = Barrier(2)

                def rotate(app):
                    barrier.wait(timeout=10)
                    return post(app, TOKEN["path"], refresh)

                with ThreadPoolExecutor(2) as pool:
                    results = list(pool.map(rotate, apps))
                assert sorted(result["code"] for result in results) == [0, 1]
                winner = next(i for i, result in enumerate(results) if result["code"] == 0)
                peer = apps[1 - winner]
                assert results[1 - winner] == failure
                pair = results[winner]["data"]
                assert peer.oauth.validate_access_token("old-access") is None
                token = peer.oauth.validate_access_token(pair["accessToken"])
                assert (token["appId"], token["userId"], token["scopes"]) == ("app", "user", ["video:read"])
                assert tokens.count_documents({"appId": "app"}) == 1
                revoke = dict(token=pair["accessToken"])
                for app in (peer, apps[winner]):
                    assert post(app, REVOKE["path"], revoke) == REVOKE["success"]["response"]["body"]
                    assert apps[winner].oauth.validate_access_token(pair["accessToken"]) is None
                assert post(apps[winner], TOKEN["path"], dict(refresh, refresh_token=pair["refreshToken"])) == failure
                assert tokens.count_documents({"accessToken": "collision"}) == 1
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
