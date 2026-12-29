# M053 · OpenAPI 限流契约

依据 [Java 限流包](../../../archive/java/video/src/main/java/com/github/makewheels/video2022/openapi/ratelimit/) 推导。[黄金样本](cases.json) 固定单实例、串行请求和时钟，未经过运行中的 Servlet 采录。

## 请求归属与配置

`RateLimitFilterConfig` 注册 `/api/v1/*`，顺序为 1。`RateLimitFilter` 依次取第一个符合条件的键：

1. OAuthContext 中非 null 的 clientId。
2. 非 null 且非空白的 X-API-Key 原值。
3. Authorization 以大小写敏感的 `Bearer ` 起始时，取该前缀后的原值，允许空串。
4. Servlet 的 remoteAddr。

前三种按应用计费，每次检查以键作 appId 查询 Mongo 的 RateLimitConfig。记录提供 minuteLimit 和 dayLimit，查无记录时取 60 和 10000。burstLimit 字段默认 120，建桶和扣减均未引用。第四种直接取 IP 配额 30 和 5000。内存 map 仅按键字符串索引，各来源共用键空间。首次创建决定桶容量及速率，后续配置更新会立即改变响应中的 Limit 值，已有桶沿用创建时的参数直到移除。

## 判定与时间

`RateLimitService.checkRateLimit` 为每个键创建两个初始满额的 TokenBucket。分钟桶和日桶分别以容量除以 60 和 86400 得到每秒补充量。消耗、读取余额或计算等待时间时按 System.nanoTime 的经过秒数乘速率补充，保留 double 小数，上限为容量。跨分钟或午夜没有整窗重置。

先尝试分钟桶，再尝试日桶，各自在余额至少 1 时扣 1。两次都成功才放行，任一失败就返回 429，另一桶已扣的 1 继续计入。每个桶的方法单独同步，两个桶之间没有事务。响应余额取扣减后再次补充的余额转 long。

## HTTP

下表中的五个头在调用下游或写入 429 之前均已设置，值为十进制字符串。

| 头 | 值 |
|---|---|
| X-RateLimit-Limit | 当前分钟配额 |
| X-RateLimit-Remaining | 分钟桶整数余额 |
| X-RateLimit-Reset | 检查时的 Unix 秒数加 60，取自墙上时钟 |
| X-RateLimit-Daily-Limit | 当前日配额 |
| X-RateLimit-Daily-Remaining | 日桶整数余额 |

放行时过滤器调用下游，由下游决定状态码和正文。仅拒绝时过滤器设置 Retry-After（秒），终止过滤链，写 HTTP 429、application/json、UTF-8。正文形如 `{"error":"rate_limit_exceeded","message":"请求频率超限","retryAfter":2}`。分钟扣减失败时选分钟桶，否则选日桶。重新补充后，余额足够时等待为 0，否则为 (1 − 余额) / 每秒速率。向上取整且最小为 1；两个桶都失败时也只算分钟桶。正文中的数字与头值一致。Reset 与 Retry-After 各自独立。

## 状态和生命周期

判定只读写当前 JVM 的 ConcurrentHashMap。每 300 秒清理一次两个桶都已回满的键。新实例或重启后的首个请求从满桶开始。应用请求无论放行或拒绝，均按 appId 尝试 upsert 到 rateLimitRecord，写两桶整数余额、当前记录时间并递增 totalRequests。快照写失败只记日志，IP 请求跳过写入。建桶不读取快照，Mongo 没有跨实例原子扣减。

`GET /api/v1/rateLimit/status` 自身也经过过滤器。控制器另按 clientId、X-API-Key、remoteAddr 选择状态键，省略 Bearer 分支。getStatus 读取余额，无桶时报告全额，返回 allowed=true、retryAfter=0，自身不扣费。

## 复用样本

每个用例独立。source 表示命中过滤器的键来源，config 为查询结果（IP 不查询）。tokensBefore 是上次补充后的两个余额，null 表示本次新建满桶。elapsedSeconds 为至本次检查的单调时钟间隔，检查期间冻结两种时钟。wallEpochSeconds 是检查当时的墙钟。expected.headers 仅列过滤器产生的头，放行用 chain=true 表示下游接管。拒绝样本给出最终 HTTP 状态、内容类型和解码后的 JSON 对象。M054 再接入共享限流和多实例并发验证。

## M054 · 可选共享限流

装配方构造 `MongoRateLimitStore(database_provider)`，显式调用一次 `ensure_ttl_index()`，并将适配器作为 `rate_limits` 传给 `RequestCycle`。已解析的 OAuth clientId 可通过 `run(..., client_id=...)` 传入。默认请求链不启用限流。

新集合 `rateLimitBucket` 以原始键作唯一 _id，可能包含认证凭据，访问权限应与凭据存储一致。每次检查用一次 MongoDB 单文档更新管道创建或更新桶，返回本次扣费后的状态。所有实例使用数据库的毫秒时钟，余额保留不足一个令牌的部分。应用配额从 `rateLimitConfig` 查询。TTL 的 expiresAt 取两个桶都回满的最早时刻，后台清理可以延迟。即使文档尚未清理，请求也会按经过时间补充。旧 Java 的 `rateLimitRecord` 快照不参与共享扣减。
