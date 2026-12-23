import json
from datetime import UTC
from types import SimpleNamespace
from unittest.mock import Mock

from starlette.testclient import TestClient
from test_openapi_webhooks import APP_A, APP_TOKEN, NOW, Database
from test_public_video_application import Signer

from video_serverless import backend_fc
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.ports.rate_limit import RateLimitDecision

SPEC = "/api/v1/openapi"
DOCS = "/api/docs"
INDEX = "/api/swagger-ui/index.html"
CONFIG = SPEC + "/swagger-config"


def build(database_provider, **options):
    return build_backend_application(
        database_provider, Signer(), profile="prod", local_clock=lambda: NOW,
        display_timezone=UTC, worker=1, datacenter=1, **options,
    )


def test_docs_default_off():
    with TestClient(create_user_asgi(build(Database))) as client:
        assert [client.get(path).status_code for path in (DOCS, INDEX, SPEC, CONFIG, SPEC + ".yaml")] == [404] * 5


def test_public_entrypoints_and_legacy_examples():
    database_provider = Mock(side_effect=AssertionError("Public docs must not query the database"))
    with TestClient(create_user_asgi(build(database_provider, openapi_docs=True))) as client:
        redirect = client.get(DOCS + "?lang=zh", follow_redirects=False)
        page = client.get(redirect.headers["location"])
        response = client.get(SPEC, headers={"Authorization": "Bearer invalid"})
        config = client.get(CONFIG)
        head = client.head(SPEC)
        options = client.options(SPEC)
        post = client.post(SPEC)
        missing = client.get(SPEC + "/missing")

    assert redirect.status_code == 302 and redirect.headers["location"] == INDEX + "?lang=zh"
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert SPEC in page.text and "我的收藏" in page.text
    assert config.json()["url"] == SPEC and config.json()["configUrl"] == CONFIG
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    assert head.status_code == 200 and head.content == b""
    assert options.status_code == 200 and options.headers["allow"] == "GET,HEAD,OPTIONS"
    assert post.status_code == 200 and post.json() == {"code": 1, "message": "未知错误", "data": None}
    assert missing.status_code == 404
    spec = response.json()
    assert spec["openapi"] == "3.1.0"
    assert spec["info"]["title"] == "Video Platform Open API"
    assert spec["security"] == [{"bearerAuth": []}]
    assert spec["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    paths = spec["paths"]
    assert "/oauth/token" in paths and "/developer/apps" in paths
    assert "/api/v1/videos/{videoId}/upload-credentials" in paths
    assert set(paths["/api/v1/videos/{videoId}/comments"]) == {"get", "post"}
    assert "/user/getMyProfile" not in paths and SPEC not in paths
    request_schema = paths["/api/v1/playlists"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema == {"$ref": "#/components/schemas/CreatePlaylistApiRequest"}
    schemas = spec["components"]["schemas"]
    assert schemas["CreatePlaylistApiRequest"]["properties"]["title"]["example"] == "我的收藏"
    assert schemas["RegisterWebhookApiRequest"]["properties"]["events"]["example"] == [
        "video.transcode.complete", "video.deleted",
    ]
    assert schemas["OAuthTokenResponse"]["properties"]["expiresIn"]["example"] == 3600
    database_provider.assert_not_called()


def test_yaml_keeps_oauth_scope_and_existing_routes_keep_auth():
    db = Database()
    app = build(lambda: db, openapi_docs=True)
    app.openapi_users.oauth.clock = lambda: NOW
    db["oAuthApp"].docs.append({"_id": APP_A, "status": "active"})
    db["oAuthToken"].docs.append({"accessToken": APP_TOKEN, "appId": str(APP_A), "expiresAt": NOW})
    with TestClient(create_user_asgi(app)) as client:
        denied = client.get(SPEC + ".yaml")
        allowed = client.get(SPEC + ".yaml", headers={"Authorization": f"Bearer {APP_TOKEN}"})
        existing = client.get("/api/v1/users/me")
        spec = client.get(SPEC)

    assert existing.status_code == denied.status_code == 401
    assert denied.json() == existing.json() == {"code": 401, "message": "Missing or invalid Authorization header"}
    assert allowed.status_code == 200 and allowed.headers["content-type"] == "application/vnd.oai.openapi"
    # JSON is a valid YAML 1.2 representation of the same document.
    assert json.loads(allowed.content) == spec.json()


def test_fc_docs_respect_existing_rate_limit(monkeypatch):
    store = Mock()
    store.consume.return_value = RateLimitDecision(
        minute_limit=4, day_limit=2, minute_remaining=0, day_remaining=0, reset=1700000060, retry_after=2,
    )
    app = build(Database, openapi_docs=True, rate_limits=store)
    monkeypatch.setenv("BACKEND_READ_ONLY_PREVIEW", "false")
    monkeypatch.setattr(backend_fc, "get_runtime", lambda: SimpleNamespace(
        application=app, base_url="https://backend.invalid",
    ))
    http = {"method": "GET", "sourceIp": "192.0.2.1"}
    redirect = backend_fc.handler({"requestContext": {"http": {**http, "path": DOCS}}}, None)
    denied = backend_fc.handler({"requestContext": {"http": {**http, "path": SPEC}}}, None)
    assert redirect["statusCode"] == 302
    assert denied["statusCode"] == 429 and denied["headers"]["Retry-After"] == "2"
    store.consume.assert_called_once_with("192.0.2.1", False)
