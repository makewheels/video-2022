# M046 开发者鉴权契约

依据 worktree 的 Java 快照 `7cf5c4b3`。普通用户管理单数应用并换取应用 JWT；独立开发者账号管理复数 OAuth 应用，后者换取可访问 v1 的不透明 token。按 HTTP 方法和路径共 46 条，成功与失败各 46 组，另附刷新成功/失败、client secret 不匹配、accessToken/应用无效及 16 条用户关联失败样本。

[黄金样本目录](../../../../serverless/contracts/developer-auth/)中每个 JSON 对应下方一张表。每组记录 source、method、path、success、failure；request.path 是路径变量、json 是 JSON 正文、form 是表单，condition 描述失败前置条件。每组独立，成功默认相关记录存在、应用活动、资源归属匹配、额度充足。示例实体、时间和 ID 均为合成数据，按控制器/服务源码整理，未经整套 MVC/Mongo 重放。账号密码哈希和两种 compact JWT 由固定版本的 Java 库生成，签名样本使用公开测试字符串 `m046-fixture-only`，验证时钟为 2024-01-02T03:04:05Z。

表中 P 是必填路径段，Q 是 Servlet 请求参数（! 必填，? 可缺，= 后为默认），J 是必填 JSON 对象内的字段。DTO 字段缺省为 null，无字段级绑定必填注解；服务成功所需值见下方校验顺序。无显式默认值的字段沿用 Java null。所有成功响应为 HTTP 200、整数 code=0、message=success、data 为表中类型，Void 为 null；testWebhook 自定义成功消息。请求与响应的字段及 JSON 类型见同名分组夹具。路由声明分布在 developer/controller、openapi/oauth、openapi/v1、openapi/ratelimit；错误封装见 system/response 和 springboot/exception。

## 普通用户的应用与应用 JWT（legacy-app，8 条）

| 方法和路径 | 绑定 | 身份 | 成功 data | 失败样本（HTTP/业务码及 message） |
|---|---|---|---|---|
| POST /developer/app/create | J appName String | 普通用户上下文 | DeveloperApp | 缺少必需请求体 → 200/1 未知错误 |
| GET /developer/app/list | — | 普通用户上下文 | List&lt;DeveloperApp> | 按用户查询抛异常（异常日志可写） → 200/1 未知错误 |
| PUT /developer/app/{appId}/update | P appId String、J webhookUrl String、J webhookEvents String[] | 普通用户上下文 | DeveloperApp | appId 无记录 → 200/1 未知错误 |
| DELETE /developer/app/{appId}/delete | P appId String | 普通用户上下文 | Void | appId 无记录 → 200/1 未知错误 |
| POST /developer/app/{appId}/regenerateSecret | P appId String | 普通用户上下文 | DeveloperApp | appId 无记录 → 200/1 未知错误 |
| POST /developer/app/{appId}/testWebhook | P appId String | 普通用户上下文 | Void | appId 无记录 → 200/1 App not found |
| POST /developer/token/create | J appId String、J appSecret String | 应用凭据 | Map&lt;String, Object> | appId 无记录 → 200/1 未知错误 |
| POST /developer/token/verify | J token String | 应用 JWT | Map&lt;String, Object> | token 无效 → 200/1 Invalid or expired token |

## 开发者账号与控制台（developer-account，10 条）

| 方法和路径 | 绑定 | 身份 | 成功 data | 失败样本（HTTP/业务码及 message） |
|---|---|---|---|---|
| POST /developer/register | J email String、J password String、J name String、J company String | 公开 | DeveloperLoginResponse | 邮箱已注册 → 200/1 未知错误 |
| POST /developer/login | J email String、J password String | 公开 | DeveloperLoginResponse | 邮箱未注册 → 200/1 未知错误 |
| GET /developer/me | — | 账号 JWT | DeveloperVO | 移除 Authorization → 200/1 Unauthorized: invalid or missing developer token |
| POST /developer/apps | J name String、J description String、J redirectUris String[]、J scopes String[] | 账号 JWT | CreateOAuthAppResponse | 移除 Authorization → 200/1 Unauthorized: invalid or missing developer token |
| GET /developer/apps | — | 账号 JWT | List&lt;OAuthAppVO> | 移除 Authorization → 200/1 Unauthorized: invalid or missing developer token |
| DELETE /developer/apps/{appId} | P appId String | 账号 JWT | Void | 移除 Authorization → 200/1 Unauthorized: invalid or missing developer token |
| GET /developer/stats | — | 账号 JWT | DeveloperStatsResponse | 移除 Authorization → 200/1 Unauthorized: invalid or missing developer token |
| GET /developer/apps/{appId}/webhooks | P appId String | 账号 JWT | List&lt;WebhookConfig> | 移除 Authorization → 200/1 App not found or access denied |
| POST /developer/apps/{appId}/webhooks | P appId String、J url String、J events String[] | 账号 JWT | WebhookConfig | 移除 Authorization → 200/1 App not found or access denied |
| DELETE /developer/apps/{appId}/webhooks/{webhookId} | P appId String、P webhookId String | 账号 JWT | Void | 移除 Authorization → 200/1 App not found or access denied |

## OAuth 交换与撤销（oauth，2 条）

| 方法和路径 | 绑定 | 身份 | 成功 data | 失败样本（HTTP/业务码及 message） |
|---|---|---|---|---|
| POST /oauth/token | Q grant_type String!、Q client_id String?、Q client_secret String?、Q refresh_token String? | client 凭据或 refresh_token | OAuthTokenResponse | 未知 grant_type → 200/1 Unsupported grant_type: example |
| POST /oauth/revoke | Q token String! | 公开 | Void | 缺少 token 参数 → 200/1 未知错误 |

## OpenAPI 资源与限流状态（openapi-v1，26 条）

| 方法和路径 | 绑定 | 身份 | 成功 data | 失败样本（HTTP/业务码及 message） |
|---|---|---|---|---|
| GET /api/v1/users/me | — | OAuth 应用＋userId | User | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/users/{userId} | P userId String | OAuth 应用 | Map&lt;String, Object> | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/videos | J rawFilename String、J size Long、J videoType String、J ttl String | OAuth 应用＋存在的 User | JSONObject | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/videos | Q page int=1、Q size int=20 | OAuth 应用＋存在的 User | VideoListVO | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/videos/{videoId} | P videoId String | OAuth 应用 | VideoVO | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| PATCH /api/v1/videos/{videoId} | P videoId String、J title String、J description String、J visibility String、J tags String[]、J category String | OAuth 应用＋存在的 User | Video | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| DELETE /api/v1/videos/{videoId} | P videoId String | OAuth 应用＋存在的 User | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/videos/{videoId}/upload-credentials | P videoId String | OAuth 应用＋存在的 User | JSONObject | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/videos/{videoId}/upload-complete | P videoId String | OAuth 应用＋存在的 User | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/videos/{videoId}/transcode | P videoId String | OAuth 应用 | List&lt;Transcode> | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/videos/{videoId}/play | P videoId String | OAuth 应用 | JSONObject | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/videos/{videoId}/comments | P videoId String、Q page int=0、Q pageSize int=20、Q sortBy String=createTime | OAuth 应用 | CommentPageVO | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/videos/{videoId}/comments | P videoId String、J content String、J parentId String | OAuth 应用＋存在的 User | Comment | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| DELETE /api/v1/comments/{commentId} | P commentId String | OAuth 应用＋存在的 User | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/playlists | J title String、J description String | OAuth 应用＋存在的 User | Playlist | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/playlists | Q page int=1、Q size int=20 | OAuth 应用＋userId | List&lt;Playlist> | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/playlists/{id} | P id String | OAuth 应用 | Playlist | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| PATCH /api/v1/playlists/{id} | P id String、J title String、J description String | OAuth 应用＋存在的 User | Playlist | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| DELETE /api/v1/playlists/{id} | P id String | OAuth 应用＋存在的 User | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/playlists/{id}/items | P id String、J videoId String | OAuth 应用＋存在的 User | Playlist | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| DELETE /api/v1/playlists/{id}/items/{itemId} | P id String、P itemId String | OAuth 应用＋存在的 User | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/notifications | Q page int=0、Q size int=20 | OAuth 应用＋存在的 User | NotificationPageVO | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| POST /api/v1/webhooks | J url String、J events String[] | OAuth 应用 | WebhookConfig | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/webhooks | — | OAuth 应用 | List&lt;WebhookConfig> | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| DELETE /api/v1/webhooks/{id} | P id String | OAuth 应用 | Void | 移除 Authorization → 401/401 Missing or invalid Authorization header |
| GET /api/v1/rateLimit/status | — | OAuth 应用 | RateLimitResult | 移除 Authorization → 401/401 Missing or invalid Authorization header |

## 凭据、所有者与校验顺序

| 入口与来源 | 实际校验顺序 | 失败出口 |
|---|---|---|
| 普通用户 token，来自 GET /user/submitVerificationCode | 验证手机验证码后更新 User.token（Snowflake 十进制字符串）。PutTokenInterceptor 先取非空 token 请求头，否则取同名请求参数的第一项，再按 token 查 User、写入 UserHolder，请求结束清理。旧 token 随字段替换失效。 | 普通用户的 CheckTokenInterceptor 只覆盖枚举的路径；单数 /developer/app 没注册这个强制检查。创建和列表直接使用可空 userId，不能给它们补写统一 401。 |
| DeveloperApp 的 appId + appSecret | 创建时生成无连字符 UUID、32 字符随机 secret，另生成 webhookSecret。应用集合 developerApp 按 appId 唯一查询。签发顺序为应用存在、status 等于 active、明文 secret 相等。 | 服务分别抛 Invalid appId、App is not active、Invalid appSecret，对客户端都是 200/1 未知错误。 |
| 应用 JWT，来自 POST /developer/token/create | POST /developer/token/verify 从 JSON 取 token，解析签名及时间，再取 appId、userId、iat、exp，追加布尔 valid。验证时不再读取应用记录。 | 解析异常统一 200/1 Invalid or expired token。重建 appSecret 影响以后换票；已签出的 JWT 有自己的过期时间。 |
| 开发者账号，Mongo Developer | 注册按原 email 查重、BCrypt 加盐保存、再登录。登录依次查 email、检查 active、checkpw，成功返回 token/developerId/email/name。账号初始 active。 | 重复邮箱、邮箱不存在、停用、密码错分别走 Email already registered、Invalid email or password、Developer account is suspended、Invalid email or password；对外同为 200/1 未知错误。 |
| 开发者账号 JWT，来自注册或登录 | 复数 apps、me、stats 从 Authorization 精确取 Bearer 前缀，验签、validate(0)、取 developerId。me 再按 ID 查人；应用列表按 developerId 查。 | 缺失、无效或过期见表；me 查无记录为 200/1 Developer not found。其他账号 JWT 操作没有统一重查账号状态。 |
| OAuthApp 的 clientId + clientSecret | 两者均为独立 simpleUUID；创建时 Mongo 保存 clientSecretHash，保存后才将内存字段换为一次展示的明文。列表 VO 仅含 id、clientId、name、description、redirectUris、scopes、rateLimitTier、status、createTime。按 clientId 找应用、检查 active、BCrypt.checkpw。 | 200/1 Invalid client credentials。创建返回 appId 对应 Mongo id，使用时与 clientId 分开。 |
| OAuth accessToken | 限流过滤器先执行，随后 OAuthInterceptor 检查 Bearer、查 accessToken、判断 expiresAt、按 token.appId 查活动应用，再把 app、userId、scopes 放进 OAuthContext，请求结束清理。 | 头缺失或格式错 401/401 Missing or invalid Authorization header；查无 token 或过期 401/401 Invalid or expired access token；查无应用或非 active 为 403/403 OAuth application is not active。三者 JSON 只有 code、message。 |

**持久化与轮换。** 单数路径返回完整 DeveloperApp（含 appSecret 和 webhookSecret）；更新只应用非 null 的 webhookUrl/webhookEvents，空数组可清空。更新、删除、重建先查应用再比 userId，服务异常统一 200/1 未知错误。重建只换 appSecret 并更新时间。testWebhook 自行返回 200/1 App not found 或 App does not belong to this user，成功 message 是 Test webhook sent，代表发起异步调用。复数路径的创建默认 standard/active；删除按 Mongo id 查应用、检查 developerId，失败统一 200/1 未知错误。仅删除应用记录，此后 accessToken 在应用检查阶段失败。此路径没有更新或重建 clientSecret 的映射。控制台 Webhook 列表与创建使用已验证所有者的 OAuthApp.id；删除还检查 webhook.appId，不匹配返回 200/1 Webhook not found。stats 按该开发者应用汇总请求及 Webhook 配置、投递数。

**签名与密码。** Hutool 5.8.25 的 BCrypt.gensalt() 使用 16 字节随机盐、2a 版本、成本 10。账号密码与 OAuth clientSecret 各自 hashpw，校验读取旧完整编码串交给 checkpw。DTO 中密码长度说明是文案，源码未做长度约束。两种 JWT 都注入 developer.jwt-secret（环境覆盖 DEVELOPER_JWT_SECRET），有效期均为 24 小时，均无刷新路由。账号由 Hutool JWT 默认 HS256 签发，直接使用 String.getBytes()，无显式字符集和补齐，claims 是 developerId/email/iat/exp。应用由 JJWT 0.12.6 使用 UTF-8 字节，短于 32 字节在右侧补零到 32，再用 Keys.hmacShaKeyFor 和 signWith(key)；32–47、48–63、至少 64 字节分别选择 HS256、HS384、HS512。claims 是 appId/userId/iat/exp，签名输入是 compact JWS 两段 Base64URL 文本及中间的点。JWT 内时间是 NumericDate 秒，verify 返回的 iat/exp 是 Java Date。两者各自的签发、解析及消费方法必须分别核对。

**OAuth 交换。** grant_type 为 client_credentials 时，先读 client_id/client_secret 参数；Basic 开头则 Base64 解码，按首个冒号切分，得到两段才覆盖参数。坏 Base64 走 200/1 未知错误。缺一项返回 200/1 client_id and client_secret are required。成功写 OAuthToken，同记录保存无连字符 UUID 的 accessToken、refreshToken、应用 Mongo id、空 userId、应用 scopes 快照、createTime、expiresAt。access 有效期 2 小时，仅 expiresAt.before(now) 判过期。返回 camelCase，expiresIn 为剩余毫秒整除 1000，scope 为按顺序空格连接的字符串，源列表为 null 时保持 null。接口不接收申请 scope，也没有 authorization_code、authorize、授权码存储或回调交换流程。redirectUris 是应用资料。

**刷新、撤销与权限。** refresh_token 分支仅要求 refresh_token 参数，缺失返回 200/1 refresh_token is required。按 refreshToken 查旧记录，查无记录抛 Invalid refresh token（200/1 未知错误），否则按旧 accessToken 删除整条记录，再以旧 appId、userId、scopes 签发新的一对。没有对旧 access 的过期校验、独立 refresh 到期字段、应用复验或事务。两个并发请求若都先读到旧记录，源码不保证只成功一个；删除后写入失败也无回滚。revoke 只按 accessToken 删除整条记录，未知值、重复撤销也成功。刷新后的旧 access 与 refresh 都失效。其余 grant 均返回表中的 Unsupported grant_type 加原值。

**OpenAPI 调用身份。** OAuthContext 保存 scopes，v1 控制器没有逐项读取或比对 scope 的逻辑，故表中没有凭空分配 read/write 权限。client_credentials 签发的 token 无 userId；标有「＋」的成功样本以前置的关联用户 token 记录为条件。requireUserId 在缺关联时返回 200/15 用户未登录；setupUserContext 再查 User，查无返回 200/14 用户不存在，finally 清理 UserHolder。GET users/me 查无同为 14，清空 token，长度至少 7 的手机号展示前三后四；按 id 读取则只返回公开字段。

**限流与文档入口。** RateLimitFilter 在 MVC 前覆盖 /api/v1/*，按上下文 clientId、X-API-Key、Bearer 文本、远端地址选桶。X-API-Key 仅选桶。超额先返回 HTTP 429，正文为 error=rate_limit_exceeded、message=请求频率超限、数值 retryAfter，另有 Retry-After 和 X-RateLimit 的 Limit/Remaining/Reset/Daily-Limit/Daily-Remaining 头。status 控制器使用当前应用 clientId 查询额度。该条属于 M053 的衔接面。Springdoc 扫描 /api/v1/**、/oauth/**、/developer/**，JSON 路径 /api/v1/openapi，UI /api/docs，OAuth 拦截器排除 /api/v1/openapi/**。这些是框架生成的文档资源，未计入控制器方法数。

## 业务分支与请求边界

- 视频列表和播放列表从第 1 页开始，skip=(page−1)×原 size，limit 最大 100。评论、通知从第 0 页开始，每页最多 50。控制器没有统一的负数校正。视频创建必须提供非空 videoType；USER_UPLOAD 还要求 rawFilename 非空且 size 非 null、非零，否则 200/21 视频创建参数不合法。创建返回 fileId、videoId、watchId、watchUrl、shortUrl。
- 视频详情、播放、转码和评论读取先检查视频，缺少返回 200/22 视频不存在。视频更新、删除、上传凭证、上传完成须属于 uploader，失败为 200/23 视频与上传者不匹配。凭证生成返回 null 时为 200/34 生成对象存储上传凭证失败。播放信息仅在存在 watch 时加入 watchUrl、shortUrl、watchId。
- 评论新增先建用户上下文、查视频，再验证 content。null 或 trim 后空为 200/1 评论内容不能为空，原字符串长度大于 2000 为 200/1 评论内容不能超过2000字，成功存 trim 后内容。可选 parentId 指向不存在的评论时为 200/1 父评论不存在。删除失败有 200/1 评论不存在、200/1 无权删除此评论。
- 播放列表读取或修改遇到缺失、软删分别为 200/51 播放列表不存在、200/52 播放列表已删除；所有者不符为 200/53 播放列表和用户不匹配。创建默认 PUBLIC，更新沿用原 visibility。添加单个视频采用 APPEND；移除路径的 itemId 传给 BY_VIDEO_ID。v1 Webhook 删除仅检查应用上下文后按 id 删除；控制台删除另有归属检查。
- v1 业务返回沿用所调用服务的 Result。VideoException 输出 ErrorCode 的 message；服务抛出的详细文字只进异常日志。其他 Exception（包括方法参数绑定错误）由 GlobalExceptionHandler 保存异常日志并返回 200/1 未知错误。此处假设异常日志可写。

## M056 Python 落点

通过 `build_backend_application(..., openapi_webhooks=True)` 启用三个 v1 配置接口，默认关闭。路由和业务分别位于 `openapi_webhook_routes.py` 与 `business/openapi_webhooks.py`，专用 Mongo 适配沿用 `webhookConfig` 和 `webhookDelivery` 的集合名及字段。OAuth 拒绝响应沿用 Java 拦截器的 `code`、`message` 字段。列表按应用过滤，删除按 ID 执行并保留投递历史。

隔离投递通过 `adapters/openapi_webhook_delivery.py` 的 `build_event_publisher` 组装。调用方注入发送器、任务提交、等待和时钟。事件按视频的 `apiAppId` 查活动订阅，保存 pending 后提交任务，用 UTF-8 正文计算 HMAC-SHA256，最多尝试 5 次，间隔 2、4、8、16 秒。请求构造失败由发送器以 `WebhookRequestError` 通知，网络错误记为 HTTP 状态 0。

与 Java 的差异集中在隔离装配和极端字符的存储。Python 发布器由调用方显式触发，执行器和 HTTP 发送器由调用方提供。Mongo 适配将响应截断时产生的孤立 UTF-16 代理字符写为 U+FFFD，以便保存有效的 BSON 字符串。

## 旧客户端证据

| 调用方 | 实际请求与消费方式 |
|---|---|
| web/src/utils/api.ts、Android NetworkModule.kt | Web axios 与 Android OkHttp 都注入普通用户 token 头。在 web/src、android 中未检出这四组路由的直接调用。 |
| cli/video_cli/commands/developer.py、commands/api.py、client.py | 创建/列单数应用、用 appId/appSecret 换 JWT；两个命令入口读 rateLimit/status。公共客户端发送 token 头，访问 v1 时单靠它会在 OAuth 拦截器失败。 |
| console/src/api/client.ts | 注册、登录、me、stats、复数应用和控制台 Webhook；dev_token 存 localStorage，作为 Bearer 发送。先判 HTTP，再判 Result.code，返回 data；创建应用将 wire appId 映射为前端 id。它也向单数 token/create、verify 发 JSON；该控制器读取 body。DocsPage.tsx 打开静态 api-docs.html。 |

## 源码无法确定的值与覆盖边界

部署实际签名密钥、账号 JWT 所在 JVM 默认字符集、存量 BCrypt 成本分布、生产 Mongo 索引/外部 TTL、用户关联 OAuthToken 在生产中的来源、网关覆写及并发刷新实际交错均留空。Java 能确定旧服务没有实现授权码、refresh 专属期限和每路由 scope 强制规则；这些项目不应当填写推测值。

## M047–M052 实现缺口

| 批次 | 后续需新增的模块与回归边界 |
|---|---|
| M047 | 开发者账号仓储、BCrypt 验证、注册/登录/读取及账号 JWT 校验；验证旧记录与跨实例读。 |
| M048 | 用户所有的 DeveloperApp 与开发者所有的 OAuthApp 各自仓储及管理适配；单数更新/重建、复数一次展示、删除/所有者、控制台统计。测试投递交 M055。 |
| M049 | 应用 JWS 签发/解析、配置取钥、字节补齐和时间处理；用固定时钟检验算法、声明、错误与 secret 重建前后的语义。 |
| M050 | client_credentials 参数/Basic 绑定、OAuthToken 持久化、活动应用校验、用户关联与 scopes 上下文；按原路由验收权限行为。 |
| M051 | 共享仓储的 refresh/revoke、旧凭据失效、写入失败及跨实例竞争测试。 |
| M052 | v1 用户、视频、评论、播放列表、通知、Webhook 的 HTTP 绑定、业务服务桥接、Result 与文档入口回归；对照 M053 限流和 M056 Webhook。 |
