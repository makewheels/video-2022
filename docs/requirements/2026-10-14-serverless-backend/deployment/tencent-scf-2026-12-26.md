# 腾讯云 SCF 真实部署、只读预览与验收（2026-12-26）

目标：腾讯云北京（`ap-beijing`）SCF `Event` 函数 `video-2022-backend`（Python 3.12，`index.main_handler`），自定义域名 `https://serverless.oneclick.video`。线上 Java（`oneclick.video` / `www.oneclick.video`）保持在线，未切流、未停服、未改 Java 源码。

## 云上配置与计费边界

- CLS：函数 `ClsLogsetId`/`ClsTopicId` 为空、`IgnoreSysLog=true`；区域内日志主题/日志集为 0（此前独占的日志主题与日志集已删除）。发布工具在每次变更前后都校验 CLS 为空，非空直接拒绝。
- 域名与证书：阿里云 DNS `serverless` CNAME → `1253319037.ap-beijing.tencentscf.com`（TTL 600，记录 ID `2136674007767405568`）；`@` 与 `www` 的 A 记录仍为 `101.42.94.17`。SCF 自定义域名 `serverless.oneclick.video` 绑定证书 `dRDfo8sb`（Let's Encrypt，到期 `2027-03-26 03:04:24 GMT`），映射 `video-2022-backend` `$LATEST` `/*`。
- 证书续期：`tls-cert-manager` 修复跨主域 `DNS_APEX` 判断（提交 `1b08480`），RAM 策略 `tls-cert-manager-dns` 默认版本 `v3` 增加 `acs:alidns:*:*:domain/oneclick.video`；每日定时触发保持；实调返回 `serverless.oneclick.video: skip(90d)`。
- 发布中转桶：`video-2022-code-1253319037`（北京，私有 ACL，前缀 `scf-release-staging/` 配置 1 天生命周期兜底）。本次产物 10.37 MB（Base64 约 13.8 MB）低于内联阈值 19 MB，实际未触发 COS 中转；桶内长期 0 对象。未创建任何预留并发、固定规格或包年包月资源。

## 发布流水线

- 代码：PR #312（纯标准库 TC3 客户端 `serverless/deploy/tencent_scf_api.py`、发布/回退/预览工具 `tencent_scf_release.py`、`deploy-scf.yml`、只读预览 OSS 封面签名）、PR #313（Java `deploy.yml` 忽略 `docs/**`）、PR #314（`PublishVersion` 读取 `FunctionVersion`）、PR #315（预览时区遵循 `BACKEND_TIMEZONE`）、PR #319（受限子账号初始化已存在中转桶时容忍 409 `BucketAlreadyExists`）。
- 合并 #312 时因改动 `docs/**` 触发了 Java `deploy.yml`（run `51918859084`），在“部署到服务器”前已取消，Java 未受影响；#313 合并后（`c59eb526`）与 #314/#315 合并后均只触发 CI，不再触发 Java 部署。
- 制品由 `scf-package.yml` 在 `master` 上可重现构建，再由 `tencent_scf_release.py --mode deploy` 部署；部署前保存旧 ZIP 与不可变 `PublishVersion` 快照，部署后重新下载远端 `$LATEST` 包核对 SHA256 并做 HTTP 冒烟，失败自动恢复旧代码。
- CI `deploy-scf.yml` 从 Infisical `video-2022-secrets`（prod）`/tencent-scf` 读取 `TENCENTCLOUD_SECRET_ID`/`TENCENTCLOUD_SECRET_KEY`。专用 CAM 子用户 `video-2022`（Uin `100056944612`，仅程序访问、无控制台登录）已按 infra 约定创建，挂自定义最小权限策略 `video-2022-deploy`（`299456428`）：仅 `video-2022-backend` 的 `GetFunction`/`GetFunctionAddress`/`UpdateFunctionCode`/`PublishVersion` 与中转桶 `video-2022-code-1253319037` 的 `PutObject`/`DeleteObject`/`PutBucket`/`PutBucketLifecycle`。实测对其他函数（`parcel-tracker`）的 `GetFunction`/`UpdateFunctionCode`/`PublishVersion` 与 `ListFunctions` 均为 `UnauthorizedOperation`；中转桶 put/delete 与 lifecycle 设置可用。密钥只在创建时进入本机进程内存并直接写入 Infisical（未进仓库、日志、回执或函数环境）；创建时回显的首把密钥已立即删除并重建。工作流已真实跑通（run `51924678834`，部署 master `2185ce76`，版本 11）。

## 真实发布记录

| 时间（+08） | 动作 | commit / 产物 SHA256 | 版本 |
|---|---|---|---|
| 16:02 | 部署 `32ee89cb`（run `51918962272`，10,369,948 B） | `afd1c215d72171004a6b39a33d34d98733003765f9e88460895a9bb7552d1d17` | 快照 1（旧包 `6d10d4c2…`）、发布 2 |
| 16:03 | 开启只读预览（dry-run 后 apply） | 新增 `BACKEND_READ_ONLY_PREVIEW`、`V2_PREVIEW_MONGODB_URI`、`V2_PREVIEW_MONGODB_DATABASE`、`V2_PREVIEW_COVER_OSS_SIGNING` | — |
| 16:08 | `BACKEND_TIMEZONE` `Asia/Shanghai` → `UTC` | 对齐 Java 容器 UTC 时间字符串 | — |
| 16:18:13 | 部署 `b9bcb728`（run `51920614618`，10,369,947 B） | `67da1270832d047aadf2e8c6971ac33b8d18c44be19d281aaf7fdb57a37fae29` | 快照 3（A）、发布 4 |
| 16:18:33 | 回退到产物 A（`previous-afd1c215d721.zip`） | 远端 `$LATEST` 回读 `afd1c215…` | 发布 5 |
| 16:18:53 | 重新部署目标产物 B | 远端 `$LATEST` 回读 `67da1270…` | 快照 6（A）、发布 7 |
| 16:33 | 部署合并 #313–#317 后的 master `5c02e465`（run `51922010883`，产物字节与 B 一致） | `67da1270832d047aadf2e8c6971ac33b8d18c44be19d281aaf7fdb57a37fae29` | 快照 8（B）、发布 9 |
| 16:55 | CI 工作流 `deploy-scf.yml`（run `51924678834`）以专用子用户 `video-2022` 部署合并 #318/#319 后的 master `2185ce76` | `67da1270832d047aadf2e8c6971ac33b8d18c44be19d281aaf7fdb57a37fae29` | 快照 10、发布 11（最终） |
| 17:36 | CI 工作流 `deploy-scf.yml`（run `51929041296`）部署合并 #321 后的 master `742ae093`（queryString 兼容 + 预览门禁 URL 编码串解析） | `98739edf0a9d459bbd51d4bb68d23a3e572e6825d2bb1a8b36091132deec0632` | 快照 12、发布 13 |
| 17:52 | CI 工作流 `deploy-scf.yml`（run `51930708185`）部署合并 #322 后的 master `66693057`（SCF 函数 URL 小写 query 键还原、客户端地址回退） | `b8fbec47578d3aafa12f198f49b16dcf37e2173b6671787e1ea2668e74a39175` | 快照 14、发布 15 |
| 2026-12-27 10:34 | run `52045025907` 部署合并 #324 后的 master `ce285447`（补全全部驼峰 query 参数映射与 `[]` 回退；可选只读 `ENABLE_VIDEO_DETAIL`） | `67f08e86326d2ed102bd5b2d6cd2eed010cdc064a27ac13a133952b1bb2576ee` | 快照 17、发布 18 |
| 2026-12-27 10:49 | run `52046645459` 部署合并 #325 后的 master `45577ba3`（兼容 Mongo 中 Java 旧 Long `{high,low,unsigned}` 文档） | `2b15f870d48022c513a0126638cfe6413d90c105c90e13b31f176b59ad3da3c0` | 快照 19、发布 20 |
| 2026-12-27 18:50 | run `52097339231` 部署合并 #328 后的 master `f709c998`（`AVATAR_ROLE_ARN` 装配头像 OSS/STS 路由） | `c84574a4705e71b020124187ba62495576595e7dcbaf873cf936e59ef32382e0` | 快照 21、发布 22（最终） |

> run `52044684720` 曾在探针临时非预览环境尚未恢复时触发，部署后冒烟因公开列表返回 `code:1` 在 5 次尝试后失败，自动回退到版本 15；恢复只读预览 19 键后由 run `52045025907` 成功发布。该次失败未改动线上预览配置，CLS 始终为空。

最终 `$LATEST` = `f709c998` 产物（`c84574a4…`），版本 22 Active；只读预览开启，CLS 关闭。函数环境 20 个键：业务键 14 个 + `AVATAR_ROLE_ARN`（非敏感角色 ARN）+ `BACKEND_TIMEZONE` + 4 个预览键（`BACKEND_READ_ONLY_PREVIEW`、`V2_PREVIEW_MONGODB_URI`、`V2_PREVIEW_MONGODB_DATABASE`、`V2_PREVIEW_COVER_OSS_SIGNING`）；无部署凭据。

## 只读预览与最小权限

- Mongo 只读角色 `video2022PreviewRead`：仅 `find` 权限，资源限定 `video-2022` 的 `video`、`cover`、`user` 三个集合；用户 `video2022_preview` 仅挂该角色。`connectionStatus(showPrivileges)` 回读确认仅 `find`。密码与 URI 仅写入 Infisical `video-2022-secrets` prod `/preview`（键 `V2_PREVIEW_MONGODB_URI`），未打印。
- 预览门禁实测：`GET /healthz` 200 `{"status":"ok"}`；`GET /healthCheck` 200 `ok <ms>`；`GET /video/getPublicVideoList?skip=0&limit=3` 200 `code=0`；`POST /video/getPublicVideoList` 403；`GET /video/getMyVideoList?...` 403；`X-Forwarded-Host: oneclick.video` 421。手工设置 `Host: oneclick.video` 在网关层返回 400（未到函数）。
- 私有 OSS 封面签名：公开列表返回的 `coverUrl` 为 `https` 且带 `Expires`/`OSSAccessKeyId`/`Signature`，路径与签名参数结构与 Java 一致；未签名访问私有桶返回 403；样例 6 条公开视频中有封面的 3 条，签名访问返回 404 `NoSuchKey`（历史对象已被桶级生命周期规则删除，Java 签名 URL 同样 404，根因与修复见下节）；用桶内现有对象验证签名 URL 返回 200。签名有效期 7200 秒。

## 里程碑实测结论

- **M001 / M002（已交付）**：可重现工作流产物真实部署到 SCF，commit、ZIP SHA256、回执、函数版本一致；运行环境无部署凭据；发布工具拒绝 CLS 非空与错误目标。CI 专用子用户 `video-2022` 与策略 `video-2022-deploy` 已创建，`deploy-scf.yml` 以该身份真实部署成功（run `51924678834`，版本 11），`M001` 升为已交付。
- **M003（已交付）**：产物 B 晋级 → 回退到产物 A（远端 `$LATEST` SHA 回读一致）→ 重新部署 B；每一步预览冒烟（healthCheck、healthz、写 403、非白名单 403、遗留 Host 421、公开列表 200）全部通过。
- **M004（已交付）**：真实 SCF 运行时 GET JSON/文本、403/421、原生依赖（pymongo/bson/oss2 签名）此前已验；2026-12-26 晚间在独立测试库 `video_2022_scf_probe` 上以非预览临时配置（`finally` 恢复原 19 键并核对 `env_identical`）补完：
  - **真实函数 URL 事件结构**：`{"body","headers","httpMethod","path","queryString"}`；`queryString` 是 dict 但**键全部小写**（`fileId`→`fileid`）、值已 URL 解码；`headers` 无 `Host`；**无 `requestContext`**（`sourceIp` 取不到）；`headers` 含 `x-scf-remote-addr`、`x-scf-request-id`、`x-scf-request-domain`、`x-scf-request-proto`。
  - **修复**：PR #321 兼容 `queryString` 字符串形式；PR #322（`66693057`）还原被网关小写的 19 个驼峰参数名（`fileId`/`videoId`/`clientId`/`sessionId`/`coverId`/`sortBy`/`pageSize`/`parentId`/`startDate`/`endDate`/`transcodeId`/`playbackTime`/`playbackNonce`/`playbackSign`/`showVideoList`/`shortCode`/`videoStatus`/`startTime`/`versionCode`），未知键保持原样；客户端地址在 `requestContext` 缺失时回退 `x-scf-remote-addr` → `x-forwarded-for`。
  - **base64 事件体**：以 `Invoke` 的 `ClientContext` 传 `isBase64Encoded=true` 的 `/user/updateProfile` 事件，部署的版本 15 返回 `code:0`，测试库 `user` 文档昵称/简介已写入。
  - **302 签名跳转**：`/file/access` 合法签名（HMAC 测试夹具 claim）返回 HTTP 302，`Location` 为 `https://video-2022-dev.oss-cn-beijing.aliyuncs.com/...` 且带 `Signature=`；HEAD 同样 302 且空体；缺文件（`missing-file-1`）`code:31 文件不存在`；错签名 `code:35 文件访问签名无效`；缺参/POST 为遗留绑定错误文案（HTTP 200 `code:1 未知错误`，`exceptionLog` 记 `Required file access parameter is missing` / `Request method is not supported`）。`Location` 直连 GET 返回 404（测试 key 在 dev 桶本就不存在，与 Java 一致）。`/file/access` 不进 `requestLog`（既有设计）。
  - **客户端 IP**：非预览探针写入的 `requestLog`（如 `/user/updateProfile`）`ip` 已为真实客户端地址（`x-scf-remote-addr`），此前为空；`requestLog` 原始 `queryString` 为还原后参数重新编码（`keyword=zzzz&limit=1&skip=0`）。
  - 探针结束后已恢复只读预览（`/healthz` 200、POST 403），函数环境 19 键一致。测试库 `video_2022_scf_probe` 与用户 `video2022_probe` 在验收后清理。
- **M005（已交付）**：SCF 真实连接 `101.42.140.207:27017`（`authSource=video-2022`），只读用户鉴权与查询成功；客户端超时与连接池参数（`serverSelectionTimeoutMS=3000`、`connectTimeoutMS=3000`、`socketTimeoutMS=3000`、`waitQueueTimeoutMS=1000`、`maxPoolSize=5`、`maxIdleTimeMS=60000`）由 `test_mongo_adapter.py` 覆盖；沿用现有 Mongo 与网络路径（无 TLS，与 Java 相同），未迁库、未开放新公网入口、未新增固定费用。
- **M006（已交付）**：配置 `ap-beijing` / Python 3.12 / 1024 MB / 60 s / 版本 11（采样时为版本 9/7，产物字节相同）。热请求公开列表 15 次：0 错误，min 69.5 / p50 99.5 / p95 139.9 / max 156.5 ms；`/healthz` 10 次：0 错误，p50 61.3 / p95 70.2 ms。10 并发共 20 次公开列表：0 错误，p50 101.4 / p95 2677.7 / max 2743.9 ms（突发冷实例）。受控配置刷新后首请求 `/healthz` 1640.6 ms、第二次 92.8 ms；首请求公开列表 990.4 ms、随后 1102.2 ms，之后 6 次 72.7–143.7 ms。未设性能门槛、未保活、未开预留并发；CLS 关闭（计费红线）故无初始化日志。
- **M084（部分，仍待做）**：Java 与 SCF 预览公开列表影子对照：`skip=0&limit=3/50`、`skip=3&limit=3`、`skip=100&limit=3`、`limit=1000`、空 keyword、中文 keyword 与无结果 keyword 均 `code=0`，归一化（`coverUrl` 去除签名参数）后字段与排序完全一致。首次对照发现 `createTimeString` 相差 8 小时（Java 容器 UTC，Python 预览硬编码 Asia/Shanghai），经 `BACKEND_TIMEZONE=UTC` 与 PR #315 修复后归一化相等。非法分页（`skip=-1`、`limit=0`、非数字、缺参）预览返回 403 属门禁设计，与 Java 的 200（默认或 `code=1`）不同；全量多域影子与副作用证明待后续授权。

## 2026-12-27 Web / CLI 真实浏览器与云网络端到端探针

在版本 20（`45577ba3`，`2b15f870…`）上，用本机 Chrome（Playwright）加载已构建的 Web 静态产物，经本地同源代理转发到真实 `https://serverless.oneclick.video`，后端临时指向独立测试库 `video_2022_webprobe`（由真实公开视频 `v_2924793900001485` / `watchId=2UCFQ8`、1 条 720p 完成转码、19 个 `tsFile`、1 张封面与 1 位用户种子构成），并临时开启 `ENABLE_WATCH_LOG`、`ENABLE_VIDEO_DETAIL`、`ENABLE_PUBLIC_COMMENT_READS`。Go/Java 服务与老域名全程未动；探针结束后函数环境 19 键恢复一致、`video_2022_webprobe` 库与用户删除、临时 OSS 分片与本地凭据全部清理。

**该探针暴露并修复的两处真实兼容问题**：

- **PR #324（版本 18）**：SCF 函数 URL 还会小写化 `watchId`、`endTime`、`userId`、`playlistId`、`billId`、`commentId`、`exceptionLogId[]`、`tsIndex`、`fileType` 等驼峰 query 参数；原 19 项映射只覆盖 `/file/access` 相关参数，导致 Web 观看页 `/watchController/getWatchInfo` 报 `Watch request binding failed`。现按后端所有驼峰 query 参数生成还原表并支持 Spring MVC 的 `[]` 后缀回退，新增源码覆盖测试防止后续漏配；同时新增可选只读 `ENABLE_VIDEO_DETAIL` 旗标，仅装配 `/video/getVideoDetail`（不开放管理/删除/原片下载写路由），供 Web 观看页使用。
- **PR #325（版本 20）**：生产 Mongo 的 `video.mediaInfo.duration` / `watch.watchCount` 存在 Java 旧 Long 序列化文档 `{high, low, unsigned}`，`_long()` 此前只接受 int/float/数字字符串，遇到该类文档抛 `UserMappingError` 导致公开列表整页 `code:1`。现按高低位还原 64 位整数（含 `unsigned` 与负数），其他未验证 BSON 文档仍显式拒绝且不泄露值；新增参数化测试。

**实测结果（全部请求经真实 SCF 函数 URL，无静态桩）**：

- 首页：`GET /video/getPublicVideoList?skip=0&limit=24` → `code:0`（6 条公开视频），`GET /user/getMyProfile` → `code:0`；页面正常展示视频卡片与观看数。
- 观看页：`GET /client/requestClientId`、`GET /session/requestSessionId`、`GET /watchController/getWatchInfo?watchId=2UCFQ8&...`、`GET /video/getVideoDetail?videoId=...`、`GET /watchController/addWatchLog`、`GET /comment/getByVideoId?...&sortBy=createTime`、`POST /playback/start` 均 `code:0`。
- HLS 真播放链：主清单 → 子清单 → `/file/access`（合法签名 302 指向 `video-2022-dev` OSS HTTPS 签名 URL）→ 临时上传的 19 个测试 TS 分片 → Chrome video.js 实际解码播放（`readyState=2`、`currentTime≈1.96s`、`duration≈120.17s`、`paused=false`、`error=null`）。测试分片在验收后全部删除并确认 `NoSuchKey`。
- 心跳与会话：`POST /heartbeat/add`、`POST /playback/heartbeat` 均 `code:0`；`POST /playback/exit` 由 `navigator.sendBeacon` 以 `application/json` 发出（base64 事件体解码正常）。测试库落库：`heartbeat` 3 条、`playbackSession` 4 条（含 `heartbeatCount=1`、`exitType=CLOSE_TAB`、`totalPlayDurationMs≈19545`）、`watchLog` 3 条（含真实客户端 IP）、`requestLog` 72 条、`client`/`session` 各 5 条；观看历史由 `watchLog` 派生，页面展示 3 条记录。Web 心跳 `playerStatus=PLAYING`（大写）不写入 `progress`，与 Java `ProgressService` 要求小写 `playing` 的行为一致（Web 续播依赖 localStorage）。
- CLI（`VIDEO_CLI_BASE_URL=https://serverless.oneclick.video`）：`watch info`、`watch start`、`watch heartbeat`、`watch exit`、`watch progress`、`watch history` 全部成功；会话落库并 `exitType=CLOSE_TAB`。Android 仅调用 `/heartbeat/add`，与 Web 共用同一已验路由。
- 签名与私有桶：封面签名 URL 有效期 `Expires` 与当前时间差 7200 秒、HTTPS；未签名 OSS 访问私有桶返回 403 `AccessDenied`；签名 URL 对桶内真实对象返回 200（用测试 TS 分片验证）。

**环境限制更正（2026-12-27）**：此前记录的“历史媒体对象位于生产数据桶”不成立。线上 Java（`SPRING_PROFILES_ACTIVE=dev`）与 SCF 均指向 `video-2022-dev`，历史记录里的对象 key 也在该桶；`NoSuchKey` 的根因是该桶启用了 37 天 `Expiration` 生命周期规则，历史对象已被 OSS 删除（`video-2022-prod` 为空桶且同样有 135 天过期规则），不是 SCF 桶配置错误。详见下节。`ENABLE_WATCH_LOG` 仅在探针期间开启，线上仍保持关闭（standalone Mongo 无多文档事务，飞书通知亦未启用）。

## 2026-12-27 根因修复：OSS 生命周期过期删除导致 `NoSuchKey`

**根因确认**：

- 用主阿里云账号读取桶生命周期：`video-2022-dev` 规则 `817e4a12-4f61-4257-b9fe-5dd29a2a61c8`（Enabled，全桶）为 7 天转 IA、**37 天 `Expiration` 删除**、7 天 `AbortMultipartUpload`；`video-2022-prod` 规则 `b9498f79-8a24-4623-82d4-2c9fea5be918` 为 10 天访问时间转 IA、**135 天 `Expiration` 删除**、3 天 `AbortMultipartUpload`。两桶均未开启版本控制（versioning 状态为空），历史对象被生命周期删除后无法恢复。
- 修复前 `video-2022-dev` 仅剩 936 个对象，全部在 `videos/u_2666589900001710/` 下，最后修改日期只有 2026-11-21、2026-12-06、2026-12-15 三批；其余 1800+ 条视频记录对应的历史原片/转码/封面对象已不在桶内。Java 对同一历史 key 的签名 URL 同样 404，属平台级数据保留问题，不是迁移回归。`video-2022-prod` 列举 0 对象。

**修复**：

- 已从 `video-2022-dev` 与 `video-2022-prod` 的生命周期规则中移除 `Expiration`（保留 IA 转储与 `AbortMultipartUpload`；prod 的 `AtimeBase` 节点按 OSS 校验要求随 `Expiration` 一并移除，回读由服务端重新生成）。PUT 均返回 200，GET 回读确认两条规则已无 `Expiration`。后续上传/转码对象不再因桶规则被定期删除；已删除的历史字节不可恢复，公开列表中仍存在指向已删对象的旧记录（与 Java 行为一致，未擅自清理业务数据）。
- 原规则 XML 已备份留档（本地临时备份，含无秘密配置）；变更记录同步到 infra `aliyun/changelog/2026-12-27-video-2022-oss-lifecycle-retention.md`。

**真实存量媒体复验（不伪造分片）**：

- 选取桶内仍存在的真实视频 `v_3068438100001168`（`watchId=2Y9X0N`，`READY`，2 档转码 `tr_fc_..._720p/1080p`，474 条 `tsFile`、1 张封面、原片 110,890,169 B，对象均在 `video-2022-dev`）。
- 在独立测试库 `video_2022_realprobe`（独立用户 `video2022_realprobe`）复制该视频的 `video`/`cover`/`user`/`transcode`/`tsFile`/`file` 文档；临时将 SCF 切到该库并开启 `ENABLE_VIDEO_DETAIL`、`ENABLE_PUBLIC_COMMENT_READS`、`ENABLE_WATCH_LOG`，**未向 OSS 上传任何临时文件**。
- 经真实 SCF 实测：`/watchController/getWatchInfo?watchId=2Y9X0N` 返回 `code:0`；封面签名 URL GET 200（`image/jpeg`，141,395 B）；主清单 200（1,033 B，2 个清晰度）；1080p 子清单 200（89,588 B，237 个分片）；首个分片 `/file/access` 返回 302，`Location` 为 `video-2022-dev` OSS 签名 URL，跟随 GET 返回 200（509,104 B）。本机 Chrome/video.js 实际解码播放：`readyState=4`、`currentTime=10.74s`、`duration=1419.75s`、`paused=false`、`error=null`，无控制台错误。
- 探针后已恢复只读预览：函数环境与备份 19 键逐键一致、`BACKEND_READ_ONLY_PREVIEW=true`、CLS 为空；`/healthz` 200、公开列表 `code:0`、POST 403；测试库 `video_2022_realprobe` 与用户 `video2022_realprobe` 已删除，本地测试 URI/密钥/临时脚本已清理。

## 2026-12-27 M008 头像真实 STS/OSS 闭环

- **代码与部署**：PR #328（`f709c998`，版本 22，SHA256 `c84574a4…`）在 `backend_runtime.py` 增加 `AVATAR_ROLE_ARN` 开关：非空时用现有 `OSS_BUCKET`/`OSS_ENDPOINT`/`OSS_ACCESS_KEY_ID`/`OSS_ACCESS_KEY_SECRET` 构造 `OssAvatars` 并传入 `build_backend_application`，装配 `/user/createAvatarFile`、`/user/getAvatarUploadCredentials`、`/user/avatarUploadFinish`；未配置时三条路由保持 404。函数环境新增非敏感键 `AVATAR_ROLE_ARN=acs:ram::1618784280874658:role/role-oss-video-2022`（共 20 键，只读预览保持开启）。
- **真实 SCF HTTP + 独立测试库 `video_2022_avatarprobe`**（用户 `u_avatar_probe`，真实 `video-2022-dev` 桶与 `role-oss-video-2022`）：
  - `GET /user/createAvatarFile`（`token` 头）→ `code:0`，`fileId=f_...`，`key=avatar/u_avatar_probe/<fileId>`，`file` 文档为 `fileType=AVATAR`、`uploaderId`、`fileStatus=CREATED`、`provider=ALIYUN_OSS`、`deleted=false`、`hasLink=false`。
  - `GET /user/getAvatarUploadCredentials?fileId=...` → `code:0`，返回 `bucket=video-2022-dev`、`endpoint=oss-cn-beijing.aliyuncs.com`、临时 STS `accessKeyId/secretKey/sessionToken/expiration`（约 3 小时）与 `fileId`；用临时凭证客户端直传 35 B 测试对象成功。
  - `GET /user/avatarUploadFinish?fileId=...` → `code:0`，用户 `avatarFileId` 绑定该文件，`file` 文档逐字段不变、旧 `avatarUrl` 保留；`GET /user/getMyProfile` 返回 `video-2022-dev` HTTPS 签名头像 URL（`Expires` 差约 86400 秒），GET 200 且字节一致。
  - 失败路径：未上传对象完成 `code:31`、缺失 fileId `code:31`、另一用户取凭证 `code:33`、坏 role 取凭证 `code:34`；删除对象后完成 `code:31`。
  - 测试对象（`avatar/u_avatar_probe/` 前缀）与测试库/用户已删除，本地 RSA/URI/临时脚本已清理；SCF 环境恢复 20 键、只读预览开启、CLS 空，`/healthz` 200、公开列表 `code:0`、POST 与头像路由预览 403。
- **台账**：M008 由待做升为已交付；**110/127（86.6%），剩余 17 项**。

## 剩余 17 项

M011、M017、M029、M074、M082–M086、M088–M090、M102、M135–M138。其中切流与 Java 退役（M082–M086 的域名切换部分、M088–M090）需用户明确确认；付费平台实验/真实上传转码（M017、M029、M074）需单独授权；M011/M084/M102/M135–M138 已有 Web/CLI 真实云网络与真实存量媒体证据（见上节），剩余缺口主要是 Android 真机实测与全量多域影子对照/切流后最终验收。
