"""Offline Beijing SCF video metadata PATCH."""

import json
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_openapi_webhooks import AUTH, NOW, build
from test_route_coverage import contract
from test_scf_upload_credentials import db as db

from video_serverless import backend_scf

GOLDEN = next(row for row in contract("openapi-v1") if row["source"] == "ApiVideoController.updateVideo")


@pytest.mark.parametrize("case,status,code", [
    ("golden", 200, 0), ("partial", 200, 0), ("other", 200, 23), ("missing", 200, 22),
    ("anonymous", 401, 401), ("invalid", 401, 401), ("unbound", 200, 15), ("unknown", 200, 14),
    ("visibility", 200, 1), ("category", 200, 1), ("tags", 200, 1), ("malformed", 200, 1),
    ("default", 200, 1), ("disabled", 200, 1), ("preview", 403, None),
])
def test_patch(monkeypatch, db, case, status, code):
    success = GOLDEN["success"]
    expected = success["response"]["body"]
    row = dict(expected["data"])
    row["_id"] = row.pop("id")
    for key in ("createTime", "updateTime"):
        row[key] = datetime.fromisoformat(row[key])
    row.update(title="old", description="old", visibility="PRIVATE", tags=["old"])
    db.video.docs[:] = [row]
    fields = dict(success["request"]["json"])
    headers = AUTH
    if case == "partial":
        fields = dict(category="游戏", tags=["new"], visibility=None, uploaderId="fake", id="fake",
                      status="fake", rawFileId="fake", watch={})
    elif case == "other":
        row["uploaderId"] = "other"
    elif case == "missing":
        db.video.docs.clear()
    elif case == "anonymous":
        headers = {}
    elif case == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    elif case in ("unbound", "unknown"):
        db.oAuthToken.docs[0]["userId"] = None if case == "unbound" else "unknown"
    elif case in ("visibility", "category", "tags"):
        fields[case] = "invalid"
    elif case == "preview":
        monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")

    before = deepcopy(db.video.docs)

    def update(query, change, *, return_document):
        assert query == {"_id": row["_id"], "uploaderId": row["uploaderId"]}
        assert return_document
        row.update(change["$set"])
        return deepcopy(row)

    db.video.find_one_and_update = Mock(side_effect=update)
    options = {} if case == "default" else {"openapi_video_patch": case != "disabled"}
    app = build(db, **options)
    app.openapi_users.oauth.clock = lambda: NOW
    runtime = Mock(return_value=SimpleNamespace(application=app))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    event = {
        "httpMethod": "PATCH", "path": "/api/v1/videos/" + row["_id"],
        "headers": {"Host": "serverless.oneclick.video", "Content-Type": "application/json", **headers},
        "body": "{" if case == "malformed" else json.dumps(fields),
    }
    response = backend_scf.main_handler(event, None)
    assert response["statusCode"] == status
    if code is not None:
        body = json.loads(response["body"])
        assert body["code"] == code
    if code == 0:
        db.video.find_one_and_update.assert_called_once()
        patch = fields if case == "golden" else dict(title=None, description=None, category="游戏", tags=["new"])
        assert row == before[0] | patch
        if case == "golden":
            assert body == expected
        else:
            assert body == expected | {"data": expected["data"] | patch | {"visibility": "PRIVATE"}}
    else:
        db.video.find_one_and_update.assert_not_called()
        assert db.video.docs == before
    if case == "anonymous":
        assert body == GOLDEN["failure"]["response"]["body"]
    if case == "preview":
        runtime.assert_not_called()
