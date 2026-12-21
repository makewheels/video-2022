"""Offline Android My Videos through the Beijing SCF entry point."""

import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from test_openapi_users import NOW, USER, OpenAPIDatabase, VideoCollection, VideoCursor, insert_video
from test_openapi_webhooks import build
from test_scf_cli_upload import cli_request

from video_serverless import backend_scf

PATH = "/video/getMyVideoList"
FIRST = ("GET", PATH, {"skip": "0", "limit": "20"})


class Videos(VideoCollection):
    def find(self, query, projection=None):
        filters = dict(query)
        conditions = filters.pop("$or", [])
        rows = super().find(filters, projection)
        if not conditions:
            return rows

        def matches(row):
            for condition in conditions:
                (field, rule), = condition.items()
                assert rule["$options"] == "i"
                values = row.get(field, [])
                for value in values if isinstance(values, list) else [values]:
                    if re.search(rule["$regex"], value, re.I):
                        return True
            return False

        return VideoCursor([row for row in rows if matches(row)])

    def count_documents(self, query):
        return len(list(self.find(query)))


def setup_runtime(monkeypatch, **options):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = OpenAPIDatabase(video=Videos())
    for user in (USER, "other"):
        db.user.docs.append({"_id": user, "token": "session-" + user, "createTime": NOW, "phone": "00000000000"})
    insert_video(db, "foreign", uploaderId="other", title="A.B")
    insert_video(db, "title", visibility="PRIVATE", status="CREATED", title="A.B")
    insert_video(db, "description", description="a.b", createTime=NOW - timedelta(seconds=1))
    insert_video(db, "tag", tags=["A.b"], createTime=NOW - timedelta(seconds=2))
    insert_video(db, "literal", title="axb", createTime=NOW - timedelta(seconds=3))
    runtime = Mock(return_value=SimpleNamespace(application=build(db, **options)))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    return runtime


def test_my_videos(monkeypatch):
    setup_runtime(monkeypatch, my_videos=True)
    result = cli_request(FIRST)
    assert result["code"] == 0
    data = result["data"]
    assert set(data) == {"list", "total"} and data["total"] == 4
    assert [row["id"] for row in data["list"]] == ["title", "description", "tag", "literal"]
    row = data["list"][0]
    assert row["visibility"] == "PRIVATE" and row["status"] == "CREATED"
    assert row["createTimeString"] and row["uploaderId"] is None and row["coverUrl"] is None
    other = cli_request(FIRST, "other")["data"]
    assert other["total"] == 1 and other["list"][0]["id"] == "foreign"


def test_keyword_pages(monkeypatch):
    setup_runtime(monkeypatch, my_videos=True)
    for skip, expected in [(0, ["title", "description"]), (2, ["tag"]), (3, [])]:
        params = {"skip": str(skip), "limit": "2", "keyword": " a.b ", "userId": "other"}
        data = cli_request(("GET", PATH, params))["data"]
        assert data["total"] == 3
        assert [row["id"] for row in data["list"]] == expected


def test_access(monkeypatch):
    setup_runtime(monkeypatch)
    cli_request(FIRST, status=404)
    runtime = setup_runtime(monkeypatch, my_videos=True)
    cli_request(FIRST, None, 401)
    runtime.reset_mock()
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    cli_request(FIRST, status=403)
    runtime.assert_not_called()
