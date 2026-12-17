"""Public field descriptions and examples from the Java OpenAPI DTO annotations."""

_FIELDS = {
    "CreateOAuthAppRequest": {
        "name": ('String', '应用名称', '我的视频应用'),
        "description": ('String', '应用描述', '用于管理和播放视频内容'),
        "redirectUris": ('List<String>', '回调地址列表', ['https://myapp.com/callback']),
        "scopes": ('List<String>', '权限范围', ['video:read', 'video:write']),
    },
    "CreateOAuthAppResponse": {
        "appId": ('String', '应用ID', '660a1b2c3d4e5f6789012345'),
        "clientId": ('String', 'Client ID（用于认证）', 'app_abc123def456'),
        "clientSecret": ('String', 'Client Secret（仅创建时返回，请妥善保管）', 'secret_xyz789...'),
        "name": ('String', '应用名称', '我的视频应用'),
        "description": ('String', '应用描述', '用于管理和播放视频内容'),
        "redirectUris": ('List<String>', '回调地址列表', None),
        "scopes": ('List<String>', '权限范围', None),
        "rateLimitTier": ('String', '速率限制等级', 'standard'),
        "status": ('String', '状态', 'active'),
        "createTime": ('Date', '创建时间', None),
    },
    "DeveloperLoginRequest": {
        "email": ('String', '邮箱地址', 'developer@example.com'),
        "password": ('String', '密码', 'mypassword123'),
    },
    "DeveloperLoginResponse": {
        "token": ('String', 'JWT 令牌', 'eyJhbGciOiJIUzI1NiJ9...'),
        "developerId": ('String', '开发者ID', '660a1b2c3d4e5f6789012345'),
        "email": ('String', '邮箱', 'developer@example.com'),
        "name": ('String', '姓名', '张三'),
    },
    "DeveloperRegisterRequest": {
        "email": ('String', '邮箱地址', 'developer@example.com'),
        "password": ('String', '密码（6位以上）', 'mypassword123'),
        "name": ('String', '开发者姓名', '张三'),
        "company": ('String', '公司名称（可选）', '北京科技有限公司'),
    },
    "DeveloperStatsResponse": {
        "appCount": ('long', '应用总数', 3),
        "webhookCount": ('long', 'Webhook 配置总数', 5),
        "totalApiRequests": ('long', '累计 API 调用总数', 128),
        "webhookDeliveryCount": ('long', '累计 Webhook 投递总数', 42),
    },
    "DeveloperVO": {
        "id": ('String', '开发者ID', '660a1b2c3d4e5f6789012345'),
        "email": ('String', '邮箱', 'developer@example.com'),
        "name": ('String', '姓名', '张三'),
        "company": ('String', '公司', '北京科技有限公司'),
        "status": ('String', '账号状态', 'active'),
        "createTime": ('Date', '创建时间', None),
    },
    "OAuthAppVO": {
        "id": ('String', '应用ID', '660a1b2c3d4e5f6789012345'),
        "clientId": ('String', 'Client ID', 'app_abc123def456'),
        "name": ('String', '应用名称', '我的视频应用'),
        "description": ('String', '应用描述', '用于管理和播放视频内容'),
        "redirectUris": ('List<String>', '回调地址列表', None),
        "scopes": ('List<String>', '权限范围', None),
        "rateLimitTier": ('String', '速率限制等级', 'standard'),
        "status": ('String', '状态', 'active'),
        "createTime": ('Date', '创建时间', None),
    },
    "OAuthTokenResponse": {
        "accessToken": ('String', '访问令牌', 'at_abc123def456ghi789'),
        "refreshToken": ('String', '刷新令牌', 'rt_xyz789abc123def456'),
        "tokenType": ('String', '令牌类型', 'Bearer'),
        "expiresIn": ('Long', '过期时间（秒）', 3600),
        "scope": ('String', '权限范围', 'video:read video:write'),
    },
    "AddCommentApiRequest": {
        "content": ('String', '评论内容', '这个视频做得很好！'),
        "parentId": ('String', '父评论ID（回复时使用）', '660a1b2c3d4e5f6789012345'),
    },
    "AddPlaylistItemApiRequest": {
        "videoId": ('String', '要添加的视频ID', '660a1b2c3d4e5f6789012345'),
    },
    "CreatePlaylistApiRequest": {
        "title": ('String', '播放列表标题', '我的收藏'),
        "description": ('String', '播放列表描述', '精选视频合集'),
    },
    "CreateVideoApiRequest": {
        "rawFilename": ('String', '原始文件名', 'my-video.mp4'),
        "size": ('Long', '文件大小（字节）', 104857600),
        "videoType": ('String', '视频类型', 'SHORT'),
        "ttl": ('String', '过期时间', 'PERMANENT'),
    },
    "RegisterWebhookApiRequest": {
        "url": ('String', 'Webhook 回调地址', 'https://myapp.com/webhook'),
        "events": ('List<String>', '订阅的事件类型', ['video.transcode.complete', 'video.deleted']),
    },
    "UpdatePlaylistApiRequest": {
        "title": ('String', '播放列表标题', '更新后的标题'),
        "description": ('String', '播放列表描述', '更新后的描述'),
    },
    "UpdateVideoApiRequest": {
        "title": ('String', '视频标题', '我的第一个视频'),
        "description": ('String', '视频描述', '这是一个测试视频'),
        "visibility": ('String', '可见性：public/private', 'public'),
        "tags": ('List<String>', '标签列表', ['教程', 'Java']),
        "category": ('String', '分类', '教育'),
    },
}

_TYPES = {
    "String": {"type": "string"},
    "Long": {"type": "integer", "format": "int64"},
    "long": {"type": "integer", "format": "int64"},
    "Date": {"type": "string", "format": "date-time"},
    "List<String>": {"type": "array", "items": {"type": "string"}},
}


def _property(java_type, description, example):
    schema = {**_TYPES[java_type], "description": description}
    if example is not None:
        schema["example"] = example
    return schema


def dto_schemas():
    return {
        name: {"type": "object", "properties": {field: _property(*value) for field, value in fields.items()}}
        for name, fields in _FIELDS.items()
    }
