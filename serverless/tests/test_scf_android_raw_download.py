"""Android raw downloads through the offline Beijing SCF backend."""

from types import SimpleNamespace
from unittest.mock import Mock

from test_openapi_users import NOW, USER, OpenAPIDatabase
from test_openapi_webhooks import build
from test_scf_cli_upload import cli_request

from video_serverless import backend_scf

PATH = "/video/getRawFileDownloadUrl"
REQUEST = ("GET", PATH, {"videoId": "clip"})


def setup_runtime(monkeypatch, **options):
    monkeypatch.delenv("BACKEND_READ_ONLY_PREVIEW", raising=False)
    db = OpenAPIDatabase()
    for user in (USER, "other"):
        db.user.docs.append({"_id": user, "token": "session-" + user, "createTime": NOW, "phone": "00000000000"})
    db.video.docs.append({"_id": "clip", "uploaderId": USER, "visibility": "PUBLIC", "rawFileId": "original"})
    db.file.docs.append({"_id": "original", "key": "raw/clip.mp4"})
    lookup = Mock(wraps=db.file.find_one)
    monkeypatch.setattr(db.file, "find_one", lookup)
    runtime = Mock(return_value=SimpleNamespace(application=build(db, **options)))
    monkeypatch.setattr(backend_scf, "get_runtime", runtime)
    return runtime, lookup


def test_owner_download(monkeypatch):
    signer = Mock()
    signer.sign.return_value = "https://media.invalid/signed"
    setup_runtime(monkeypatch, raw_download_urls=signer)
    result = cli_request(REQUEST)
    assert result["code"] == 0 and result["data"] == {"url": signer.sign.return_value}
    signer.sign.assert_called_once_with("raw/clip.mp4", 7200)
    cli_request(("GET", "/video/getVideoDetail", REQUEST[2]), status=404)


def test_disabled(monkeypatch):
    setup_runtime(monkeypatch)
    cli_request(REQUEST, status=404)


def test_denied(monkeypatch):
    signer = Mock()
    runtime, lookup = setup_runtime(monkeypatch, raw_download_urls=signer)
    cli_request(REQUEST, None, 401)
    assert cli_request(REQUEST, "other")["code"] == 23
    assert cli_request(("GET", PATH, {"videoId": "missing"}))["code"] == 22
    runtime.reset_mock()
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "true")
    cli_request(REQUEST, status=403)
    runtime.assert_not_called()
    lookup.assert_not_called()
    signer.sign.assert_not_called()
