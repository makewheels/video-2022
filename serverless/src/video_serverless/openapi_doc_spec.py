"""Documentation for the three path groups scanned by Java's Springdoc configuration."""

import re

from video_serverless.openapi_doc_schemas import dto_schemas

TITLE = "Video Platform Open API"
DESCRIPTION = """视频平台开放API - 提供视频上传、播放、管理等全部功能

## 快速开始

1. 在[开发者平台](/console/)注册账号
2. 创建 OAuth 应用获取 `client_id` 和 `client_secret`
3. 调用 `POST /oauth/token` 获取访问令牌
4. 在请求头中携带 `Authorization: Bearer <token>` 调用 API

## 认证方式

- `/api/v1/**` 接口：需要 OAuth 2.0 Bearer Token
- `/developer/**` 接口：需要开发者 JWT 令牌
- `/oauth/token`：使用 client_id + client_secret 获取 token"""


_PAGE = {"page": 1, "size": 20}
_OPERATIONS = (
    ("/api/v1/users/me", "get", "获取当前用户信息"),
    ("/api/v1/users/{userId}", "get", "获取用户公开信息"),
    ("/api/v1/videos", "get", "获取视频列表", {"query": _PAGE}),
    ("/api/v1/videos", "post", "创建视频", {"body": "CreateVideoApiRequest"}),
    ("/api/v1/videos/{videoId}", "get", "获取视频详情"),
    ("/api/v1/videos/{videoId}", "patch", "更新视频信息", {"body": "UpdateVideoApiRequest"}),
    ("/api/v1/videos/{videoId}", "delete", "删除视频", {"empty": True}),
    ("/api/v1/videos/{videoId}/upload-credentials", "post", "获取上传凭证"),
    ("/api/v1/videos/{videoId}/upload-complete", "post", "通知上传完成", {"empty": True}),
    ("/api/v1/videos/{videoId}/transcode", "get", "获取转码状态", {"array": True}),
    ("/api/v1/videos/{videoId}/play", "get", "获取播放地址"),
    ("/api/v1/videos/{videoId}/comments", "get", "获取视频评论列表",
     {"query": {"page": 0, "pageSize": 20, "sortBy": "createTime"}}),
    ("/api/v1/videos/{videoId}/comments", "post", "添加评论", {"body": "AddCommentApiRequest"}),
    ("/api/v1/comments/{commentId}", "delete", "删除评论", {"empty": True}),
    ("/api/v1/playlists", "get", "获取播放列表", {"query": _PAGE, "array": True}),
    ("/api/v1/playlists", "post", "创建播放列表", {"body": "CreatePlaylistApiRequest"}),
    ("/api/v1/playlists/{id}", "get", "获取播放列表详情"),
    ("/api/v1/playlists/{id}", "patch", "更新播放列表", {"body": "UpdatePlaylistApiRequest"}),
    ("/api/v1/playlists/{id}", "delete", "删除播放列表", {"empty": True}),
    ("/api/v1/playlists/{id}/items", "post", "添加视频到播放列表", {"body": "AddPlaylistItemApiRequest"}),
    ("/api/v1/playlists/{id}/items/{itemId}", "delete", "从播放列表移除视频", {"empty": True}),
    ("/api/v1/notifications", "get", "Get notifications", {"query": {"page": 0, "size": 20}}),
    ("/api/v1/webhooks", "get", "获取Webhook列表", {"array": True}),
    ("/api/v1/webhooks", "post", "注册Webhook", {"body": "RegisterWebhookApiRequest"}),
    ("/api/v1/webhooks/{id}", "delete", "删除Webhook", {"empty": True}),
    ("/api/v1/rateLimit/status", "get", "status"),
    ("/oauth/token", "post", "获取访问令牌",
     {"query": {"grant_type": None, "client_id": None, "client_secret": None, "refresh_token": None},
      "required": ("grant_type",), "result": "OAuthTokenResponse"}),
    ("/oauth/revoke", "post", "撤销令牌", {"query": {"token": None}, "required": ("token",), "empty": True}),
    ("/developer/register", "post", "开发者注册",
     {"body": "DeveloperRegisterRequest", "result": "DeveloperLoginResponse"}),
    ("/developer/login", "post", "开发者登录", {"body": "DeveloperLoginRequest", "result": "DeveloperLoginResponse"}),
    ("/developer/me", "get", "获取当前开发者信息", {"result": "DeveloperVO"}),
    ("/developer/apps", "get", "获取应用列表", {"result": "OAuthAppVO", "array": True}),
    ("/developer/apps", "post", "创建 OAuth 应用",
     {"body": "CreateOAuthAppRequest", "result": "CreateOAuthAppResponse"}),
    ("/developer/apps/{appId}", "delete", "删除 OAuth 应用", {"empty": True}),
    ("/developer/stats", "get", "获取开发者控制台统计", {"result": "DeveloperStatsResponse"}),
    ("/developer/apps/{appId}/webhooks", "get", "获取应用的 Webhook 列表", {"array": True}),
    ("/developer/apps/{appId}/webhooks", "post", "创建应用的 Webhook", {"body": "RegisterWebhookApiRequest"}),
    ("/developer/apps/{appId}/webhooks/{webhookId}", "delete", "删除应用的 Webhook", {"empty": True}),
    ("/developer/app/create", "post", "创建开发者应用", {"body": {"appName": "string"}}),
    ("/developer/app/list", "get", "获取应用列表", {"array": True}),
    ("/developer/app/{appId}/update", "put", "更新应用信息",
     {"body": {"webhookUrl": "string", "webhookEvents": "array"}}),
    ("/developer/app/{appId}/delete", "delete", "删除应用", {"empty": True}),
    ("/developer/app/{appId}/regenerateSecret", "post", "重新生成 appSecret"),
    ("/developer/app/{appId}/testWebhook", "post", "发送测试 Webhook 事件", {"empty": True}),
    ("/developer/token/create", "post", "签发 JWT 令牌", {"body": {"appId": "string", "appSecret": "string"}}),
    ("/developer/token/verify", "post", "验证 JWT 令牌", {"body": {"token": "string"}}),
)


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _json_content(schema):
    return {"application/json": {"schema": schema}}


def _field(field_type):
    if field_type == "array":
        return {"type": "array", "items": {"type": "string"}}
    return {"type": field_type}


def _parameter(name, location, *, default=None, required=False):
    schema = _field("integer" if isinstance(default, int) else "string")
    if default is not None:
        schema["default"] = default
    return {"name": name, "in": location, "schema": schema, "required": required}


def _operation(path, summary, *, query=None, required=(), body=None, result=None, array=False, empty=False):
    data = _ref(result) if result else {"type": "object"}
    if array:
        data = {"type": "array", "items": data}
    if empty:
        data = {"type": "null"}
    envelope = {"type": "object", "properties": {"code": {"type": "integer"}, "message": {"type": "string"},
                                                  "data": data}}
    operation = {"summary": summary, "responses": {"200": {"description": "OK", "content": _json_content(envelope)}}}
    parameters = [_parameter(name, "path", required=True) for name in re.findall(r"\{([^{}]+)\}", path)]
    parameters.extend(_parameter(name, "query", default=default, required=name in required)
                      for name, default in (query or {}).items())
    if parameters:
        operation["parameters"] = parameters
    if body:
        schema = _ref(body) if isinstance(body, str) else {
            "type": "object", "properties": {name: _field(kind) for name, kind in body.items()},
        }
        operation["requestBody"] = {"required": True, "content": _json_content(schema)}
    return operation


def legacy_openapi_spec():
    paths = {}
    for path, method, summary, *options in _OPERATIONS:
        paths.setdefault(path, {})[method] = _operation(path, summary, **(options[0] if options else {}))
    return {
        "openapi": "3.1.0",
        "info": {"title": TITLE, "version": "v1", "description": DESCRIPTION,
                 "contact": {"name": "Video Platform", "url": "https://github.com/makewheels/video-2022"}},
        "security": [{"bearerAuth": []}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer",
                                              "bearerFormat": "OAuth2 Access Token",
                                              "description": "OAuth 2.0 访问令牌或开发者 JWT 令牌"}},
            "schemas": dto_schemas(),
        },
    }
