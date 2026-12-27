from types import SimpleNamespace

import pytest
from test_backend_runtime import config as config

from video_serverless import backend_runtime
from video_serverless.adapters.oss_avatars import OssAvatars


@pytest.fixture
def runtime_config(monkeypatch, config):
    monkeypatch.setattr(backend_runtime, "_bucket", lambda env: object())
    db = SimpleNamespace(with_options=lambda **options: object())
    monkeypatch.setattr(backend_runtime.MongoPublicVideoProbe, "database", lambda self: db)
    return config


def test_avatar_routes_are_absent_without_role_arn(runtime_config):
    app = backend_runtime.build_from_env(runtime_config).application
    assert app.users.avatars is None
    for path in ("/user/createAvatarFile", "/user/getAvatarUploadCredentials", "/user/avatarUploadFinish"):
        assert path not in app.routing.methods


def test_avatar_role_arn_enables_legacy_routes_with_env_oss_identity(runtime_config):
    runtime_config["AVATAR_ROLE_ARN"] = "acs:ram::0000000000000000:role/fixture"
    app = backend_runtime.build_from_env(runtime_config).application
    avatars = app.users.avatars
    assert avatars is not None and isinstance(avatars.objects, OssAvatars)
    for path in ("/user/createAvatarFile", "/user/getAvatarUploadCredentials", "/user/avatarUploadFinish"):
        assert app.routing.methods[path] == "GET"
    assert avatars.objects._role_arn == runtime_config["AVATAR_ROLE_ARN"]
    assert avatars.objects._bucket == runtime_config["OSS_BUCKET"]
    assert avatars.objects._endpoint == runtime_config["OSS_ENDPOINT"]
    assert avatars.objects._access_key_id == runtime_config["OSS_ACCESS_KEY_ID"]


def test_blank_avatar_role_arn_stays_disabled(runtime_config):
    runtime_config["AVATAR_ROLE_ARN"] = "   "
    app = backend_runtime.build_from_env(runtime_config).application
    assert app.users.avatars is None
    assert "/user/createAvatarFile" not in app.routing.methods
