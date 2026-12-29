# v2 与 Java 并存交接

> 历史交接按当时的提交记录，当前功能与上线状态见[迁移状态](../docs/migration/README.md)。

## 当前唯一新后端目标（2026-12-19）

- 2026-12-26 腾讯云 SCF 线上只读预览已开启：`https://serverless.oneclick.video`（`video-2022-backend`，当前 `$LATEST` = 版本 22 = master `f709c998` 产物 `c84574a4…`，由 `deploy-scf.yml` run `52097339231` 发布；预览仍开启）。函数环境 `BACKEND_READ_ONLY_PREVIEW=true`、`BACKEND_TIMEZONE=UTC`、`AVATAR_ROLE_ARN=acs:ram::1618784280874658:role/role-oss-video-2022`（非敏感，启用头像 OSS/STS 路由）、`V2_PREVIEW_MONGODB_URI`（只读用户 `video2022_preview`）、`V2_PREVIEW_MONGODB_DATABASE=video-2022`、`V2_PREVIEW_COVER_OSS_SIGNING=true`；CLS 为空。发布/回退工具 `serverless/deploy/tencent_scf_release.py` 与 `deploy-scf.yml` 已合并；CI 专用 CAM 子用户 `video-2022`（策略 `video-2022-deploy`）与 Infisical `video-2022-secrets` prod `/tencent-scf` 已就绪并实跑通过；M001–M006（含 M004）实测验收入已交付，台账 109/127（剩 18 项），详见[验收记录](../docs/requirements/2026-10-14-serverless-backend/deployment/tencent-scf-2026-12-26.md)。SCF 函数 URL 事件把 query 键全部小写且不带 `requestContext`，适配器已还原全部驼峰 query 参数名（含 `[]` 回退）并用 `x-scf-remote-addr` 回填客户端 IP；`_long()` 兼容 Mongo 中 Java 旧 Long `{high,low,unsigned}` 文档。2026-12-27 在独立测试库以本机 Chrome/CLI 对真实函数 URL 完成 Web 观看页/HLS 播放/心跳/会话/历史端到端探针（PR #324/#325），探针后恢复只读预览并清理；随后查明 `NoSuchKey` 根因为 `video-2022-dev`/`video-2022-prod` 的 37/135 天生命周期 `Expiration` 删除历史对象（非桶配置错误），已移除两桶 `Expiration`（保留 IA 转储与 `AbortMultipartUpload`），并用桶内仍存在的真实视频 `v_3068438100001168`（`watchId=2Y9X0N`）经真实 SCF 复验封面/清单/`/file/access` 302/OSS 签名分片与 Chrome 真播放，未上传临时分片；M008 头像真实 STS/OSS 闭环已通过真实 SCF HTTP 验收并升为已交付（PR #328，版本 22；独立测试库/对象已清理，函数环境 20 键），台账 110/127（剩 17 项），剩余缺口为 Android 真机、付费真实上传/转码实验、切流与 Java 退役最终验收。Java 仍在线、未切流。

- 2026-12-21 M136 Android 原片下载单项离线回归（875a4878，宿主基线 1744 passed、1391 skipped，本轮未重跑全量）。仅模拟腾讯北京 SCF video-2022-backend，Host serverless.oneclick.video。GET /video/getRawFileDownloadUrl?videoId=… 默认 404。显式注入 raw_download_urls 后，普通登录且确认上传者本人才能按 rawFileId 查询 file.key，按 Java 的 7200 秒签名返回 data.url。Java 在控制器校验归属，Python 额外要求普通登录，路由门禁保留严格集合比对。
  - 合成内存数据与假签名器经 backend_scf.main_handler 验证成功、匿名 401、越权 code 23、视频不存在 code 22、预览在获取运行时前 403。拒绝时未查原片 key、未签名，预览白名单未改。test_scf_android_raw_download、test_route_coverage、test_boundaries 共 31 passed、1 条 Starlette 弃用警告，Ruff 全目录通过。未接真实数据库、云或真机，未打包、部署或切流。

- 2026-12-21 M136 Android「我的视频」单接口离线验证（da9e2231，宿主全量 1741 passed、1391 skipped、0 failed，本轮未重跑全量）。仅模拟腾讯北京 SCF video-2022-backend，Host serverless.oneclick.video。合成内存数据经 backend_scf.main_handler 复现普通登录 GET /video/getMyVideoList?skip=0&limit=20 返回 404。工厂显式 my_videos=True 后按普通登录用户查询，默认仍 404，匿名 401，只读预览在获取运行时前 403，白名单未改。
  - 复用 OpenAPI 自有视频查询及 VideoVO，按 uploaderId 隔离，含私有及未就绪视频。可选 keyword 去首尾空白后对标题、描述、标签做忽略大小写的字面匹配。按创建时间倒序，data.list 按 skip、limit 分页，data.total 为本人匹配总数。OpenAPI 仍不传关键词。
  - test_scf_android_my_videos、test_route_coverage、test_boundaries 合跑 31 passed、0 skipped、0 failed，另跑 OpenAPI 自有列表 1 passed，各有 1 条 Starlette 弃用警告。Ruff 全目录通过。未连接真实数据库、云或 Android 真机，未打包、部署或切流，M136 整体验收仍待完成。

- 2026-12-21 M137（基线 2d4dc5a5，宿主全量 1740 passed、1391 skipped，本轮未复跑全量）。仅离线模拟腾讯北京 SCF video-2022-backend，Host serverless.oneclick.video。工厂显式注入 local_transcode_finish 后，LocalTranscodeApplication 以普通登录保护 POST /transcode/local/finishTranscode?transcodeId=…，复用 LocalTranscodeFinish。仅开启登记仍 404。路由清单和 Java 拦截器门禁按实际装配核对。
  - main_handler 沿用登记返回的 720p ID。匿名 401、越权 code 23、预览获取运行时前 403。假播放列表缺分片时 HTTP 200、code 1，未误完成。补齐后登记产物并保存 FINISHED，视频 READY。串行重放成功，无重复登记、完成事件或 READY 回调，完成后仍拒绝越权。未调用整视频扫描或开放私有事件。
  - 指定 test_scf_cli_local、test_local_transcode_finish、test_route_coverage、test_boundaries 合跑 49 passed、0 skipped、0 failed，1 条 Starlette 弃用警告。Ruff 全目录通过。仅合成数据与内存依赖，未验证真实存储、数据库、转码或并发重放，未接生产、打包、部署或切流。

- 2026-12-21 M137 LOCAL 单档完成业务已隔离验证，尚未接线。腾讯北京 SCF video-2022-backend（serverless.oneclick.video）的 POST /transcode/local/finishTranscode 仍未开放，未改预览、私有事件、默认开关或全视频扫描。
  - LocalTranscodeFinish.finish(user_id, transcode_id) 按 ID 查任务，校验 LOCAL、用户和视频归属后才允许 FINISHED 重放。额外拒绝非 LOCAL 的 currentProvider 和跨视频播放列表或分片。仅目标档调用 LocalOutputRegistration.register，产物或登记异常直接抛出，可能保留已写文件。成功后保存 FINISHED 和完成时间，VideoReadiness 只汇总各档状态，再调用注入的完成事件发布器和 READY 回调。未扫描其他档产物或封面。
  - 新增 19 例假端口测试，与 test_scf_cli_local、test_route_coverage、test_local_transcodes、test_local_output_registration、test_local_scan_application、test_video_readiness、test_boundaries 合跑 59 passed、158 skipped、0 failed，未配置 Mongo，1 条 Starlette 弃用警告。Ruff 全目录通过。宿主基线 1721 passed、1391 skipped、0 failed，本轮未全量复跑，未验证并发重放，未打包或部署。

- 2026-12-21 M137 CLI LOCAL 单档完成受阻（基线 a5b341c0）。离线模拟腾讯北京 SCF video-2022-backend，Host serverless.oneclick.video。在同一合成应用登记 720p 后，沿用返回 ID 经 backend_scf.main_handler 请求 POST /transcode/local/finishTranscode?transcodeId=…，普通登录、匿名和其他用户均为 HTTP 404。只读预览在获取运行时前返回 403。视频、文件、转码记录、队列、对象调用及 ID 分配均无变化。
  - test_route_coverage 将该接口列入 OUTSIDE_BACKEND。Java 校验 LOCAL 和归属后完成单档，LocalScanApplication.scan 按视频遍历各档及封面并推进视频状态，产物异常可留在 pending。缺少可安全复用的单档完成入口，未接入私有扫描事件或修改路由。宿主无 Mongo，定向 test_scf_cli_local、test_route_coverage、test_local_transcodes 共 12 passed、35 skipped、0 failed，Ruff 通过，未全量复跑。

- 2026-12-21 M137 CLI LOCAL 单档登记（80b1d2ac，宿主隔离基线 1663 passed、1448 skipped、0 failed，未配 Mongo，本次未全量复跑）。test_scf_cli_local.py 复用 cli_request 和 upload_runtime，同一内存应用显式启用视频管理及 LOCAL 登记，经 backend_scf.main_handler 离线模拟腾讯北京 SCF video-2022-backend，Host serverless.oneclick.video。合成 1280×720 原片创建、假签发、模拟文件完成及原片完成后，沿用返回的 videoId 请求 POST /transcode/local/createTranscode。
  - 核对单档 720p 归属、源文件、媒体信息、状态、transcodeId、outputDir、m3u8Key 和 uploadCredentials。匿名 HTTP 401、越权 code 23、预览在获取运行时前 HTTP 403，业务记录、签发和队列均无变化。原片完成通知投递一次内存任务，登记未新增投递，未执行消费者。
  - 宿主隔离定向 test_scf_cli_upload、test_scf_upload_flow、test_route_coverage、test_scf_cli_local 共 14 passed、0 failed，1 条 Starlette 弃用警告，Ruff 全目录通过。未复现登记不兼容。仅改测试和交接，默认开关不变，未实际上传、转码或部署。

- 2026-12-21 M137 普通 CLI 非 LOCAL 上传（基线 5fdc77dd，宿主 1719 passed、1391 skipped、0 failed，本次未全量复跑）。test_scf_cli_upload.py 复用内存装配，显式启用创建、假对象、视频管理及队列。同一腾讯北京 SCF video-2022-backend 应用经 backend_scf.main_handler 离线模拟 serverless.oneclick.video，普通 token 串联创建、按返回 fileId 取凭证并核对六字段、文件完成、updateInfo、rawFileUploadFinish。投递前标题、描述、PRIVATE 已落库，串行重放仅投递一次。跨用户取凭证和更新、匿名完成及五步预览均拒绝且无副作用。Java 与既有契约允许其他登录用户触发最终完成，保留原语义。与 test_scf_upload_flow.py、test_route_coverage.py 合跑 13 passed、1 条 Starlette 弃用警告，Ruff 全量通过。未改运行时或默认开关，未部署。

- 2026-12-21 M137（533afbc2，宿主 1719 passed、1391 skipped、0 failed，未全量复跑）。test_scf_upload_flow.py 在同一腾讯北京 SCF video-2022-backend 内存应用经 backend_scf.main_handler 请求 GET /file/uploadFinish，Host serverless.oneclick.video，沿用创建响应 fileId。无鉴权或仅 OAuth Bearer 返回 401，其他用户 token 返回业务码 33，预览初始化前 403，均无业务副作用。恢复后上传者普通 token 使文件 READY，OpenAPI 完成及重放仅投递一次。与 test_scf_upload_complete.py、test_route_coverage.py 合跑 25 passed，1 条 Starlette 弃用警告，Ruff 通过。未发现运行时缺陷，未改默认开关，未部署。

- 2026-12-21 M137 OpenAPI 上传跨请求回归（基线 e9b69146，宿主 1718 passed、1391 skipped、0 failed，本次未全量复跑）。新增 tests/test_scf_upload_flow.py，仅离线模拟腾讯北京 SCF video-2022-backend，Host 为 serverless.oneclick.video。同一工厂应用显式启用创建并注入假签发器与内存队列。固定 ID 生成器，保留 MongoCreationWrites 对空内存视频和文件集合的实际写入。三个 POST 均经 backend_scf.main_handler，后续路径使用创建响应的 videoId。
  - 核对双向关联、归属和签发 key。另一绑定用户请求凭证或完成返回 23，无写入、签发或投递。提前完成返回 32。直接调用同一应用的 FileUploads.finish，以返回的 fileId 和假元数据完成文件，未手补记录，未覆盖文件回调 HTTP 鉴权。预览三请求均在获取运行时前返回 403。恢复后完成及串行重放均成功，仅一条已确认任务、一次投递。
  - serverless 下 .venv/bin/python -m pytest tests/test_scf_{video_create,upload_credentials,upload_complete,upload_flow}.py tests/test_route_coverage.py -q 共 59 passed、0 failed，1 条 Starlette 弃用警告。.venv/bin/ruff check . 通过。未复现运行时不兼容，默认关闭及开关保持原样。未验证真实数据库、云服务、上传、转码或并发重放，未打包、部署或切流。

- 2026-12-21 M137 OpenAPI POST /api/v1/videos（44e99987，宿主基线 1696 passed、1391 skipped、0 failed，本次未全量复跑）。腾讯北京 SCF video-2022-backend 仅经 backend_scf.main_handler 离线模拟 Host serverless.oneclick.video。改前黄金请求 HTTP 200、code 1，匿名 HTTP 200。仅工厂 openapi_video_create=True 且 creation_base_url 已装配普通上传创建服务时允许 POST。默认、关闭或缺服务仍拒绝。
  - OAuth 绑定用户须存在。仅绑定 rawFilename、size、videoType、ttl。沿用普通创建校验、永久存储及相同的 watchUrl 和 shortUrl，黄金样本的两个占位链接按服务实际规则断言。未接入 YouTube 任务。
  - 新增 22 例合成内存测试，覆盖创建写入、伪造身份及模式、参数错误、匿名和未绑定、预览初始化前 403、拒绝无创建写入、GET 用户隔离及方法边界。uv 离线缓存锁受限，使用现有 .venv 与严格路由、PATCH、DELETE、OpenAPI 用户、上传凭证及完成合跑 147 passed、0 failed，1 条 Starlette 弃用警告。变更 Python 文件 Ruff 通过。未访问真实数据库或云服务，未打包、部署或切流。

- 2026-12-21 M137 OpenAPI DELETE /api/v1/videos/{videoId}（d7777c6b）。腾讯北京 SCF video-2022-backend 仅通过 backend_scf.main_handler 离线模拟 Host serverless.oneclick.video。接入前成功请求返回 HTTP 200、code 1，匿名请求返回 HTTP 200。工厂须显式 openapi_video_delete=True 且有 bucket 才接入 OAuth 和 VideoDeletion。默认、显式关闭、仅开 video_admin 与 PATCH、缺 bucket 均拒绝。
  - 新增 18 例，用内存数据及 mock 删除端口验证黄金响应、路径 ID 与 OAuth 用户参数、匿名及无效令牌、未绑定及用户缺失、视频缺失及越权、快照失败映射、拒绝无删除调用、预览初始化前 403 和方法边界。与严格路由、PATCH、OpenAPI 用户、上传凭证及完成合跑 125 passed、1 条 Starlette 弃用警告。uv 离线缓存锁受限，使用现有 .venv。变更 Python 文件 Ruff 通过。未全量复跑、真实删除或部署。

- 2026-12-21 M137 OpenAPI PATCH /api/v1/videos/{videoId}（基线 79b514ee，宿主 1663 passed、1391 skipped、0 failed，未全量复跑）。腾讯北京 SCF video-2022-backend 仅经 backend_scf.main_handler 内存模拟 serverless.oneclick.video。先复现成功及匿名请求均 HTTP 200、code 1。默认及显式关闭仍拒绝方法，仅工厂 openapi_video_patch=True 时进入 OAuth，匿名 401，预览初始化前 403。POST、DELETE 未放开。
  - 复用 VideoAdmin.update 和上传者条件写，路径指定视频。按 Java 语义缺省 title、description 写 null，visibility、tags、category 为 null 时保留。新增 15 例验证黄金响应、内存落库、越权及失败无写。与路由鉴权、OpenAPI 用户及播放列表、上传凭证及完成、视频管理合跑，首次本机回环绑定被拒导致 7 个夹具错误，限制 PATH 排除 mongod 后离线 134 passed、7 skipped、0 failed，1 条 Starlette 弃用警告。变更 Python 文件 Ruff 通过。未打包、部署或真实验收。

- 2026-12-21 M137 开发者控制台 DELETE /developer/apps/{appId}/webhooks/{webhookId}（基线 8f6a2608，宿主 1656 passed、1391 skipped，未全量复跑）。黄金成功和未鉴权先复现 404。独立工厂仅在 apps_enabled 开启时复用身份和应用归属校验，按应用存储 ID 与 Webhook _id 联合删除 webhookConfig。缺失、跨应用和重复删除均返回 HTTP 200、code 1、Webhook not found。开发者工厂契约已无缺失路由，主入口默认值未变。
  - 内存验证只删目标、鉴权及归属拒绝、关闭和上述失败场景。腾讯北京 SCF video-2022-backend 仅离线模拟 serverless.oneclick.video 只读预览拒绝 403。开发者应用、独立工厂契约和 OpenAPI Webhook 定向测试 98 passed，变更 Python 文件 Ruff 通过。未打包、部署或真实验收。

- 2026-12-21 M137 开发者控制台 POST /developer/apps/{appId}/webhooks（基线 6b2e3bee，宿主 1645 passed、1390 skipped，未全量复跑）。黄金成功和失败先复现 404。独立工厂仅在 apps_enabled 开启时复用 GET 身份和归属校验，以存储 ID 注册，仅接收 url、events，服务端生成 secret、状态和时间。覆盖伪造字段、越权及缺失无写、默认关闭。严格覆盖仅余 DELETE。
  - 腾讯北京 SCF video-2022-backend 仅离线模拟 serverless.oneclick.video 预览拒绝 403。内存开发者应用、开发者工厂契约及 OpenAPI Webhook 测试 91 passed，变更文件 Ruff 通过。未启用主入口或投递，未部署及真实验收。

- 2026-12-21 M137 开发者控制台 GET /developer/apps/{appId}/webhooks（宿主基线 8bc267ea，1635 passed、1390 skipped，未全量复跑）。独立开发者工厂开启 apps_enabled 后先复现黄金成功和失败两例 404。现复用开发者身份、OAuth 应用归属条件和 webhookConfig 查询，按已验证应用的存储 ID 读取，不触发 webhook 建索引。无权和不存在统一返回 HTTP 200、code 1。POST、DELETE 仍缺失。
  - 腾讯北京 SCF video-2022-backend 未装配该工厂，未改主入口。仅通过 backend_scf.main_handler 模拟 serverless.oneclick.video 预览拒绝 403。工厂层覆盖隔离、关闭及读取失败。全局 uv 缓存无法加锁，改用 uv run --offline --no-cache --no-sync 复用现有环境，test_developer_apps.py、test_route_coverage.py::test_developer_factory_contract 和 test_openapi_webhooks.py 合计 84 passed，变更 Python 文件 Ruff 通过。仅内存验证，未打包、未部署、未真实验收。

- 2026-12-21 M137 OpenAPI 上传完成离线回归（宿主基线 f04683d3，1622 passed、1390 skipped，未全量复跑）。test_scf_upload_complete.py 经 backend_scf.main_handler 模拟腾讯北京 SCF video-2022-backend，Host 为 serverless.oneclick.video。显式装配队列时先复现 10 例 404。POST /api/v1/videos/{videoId}/upload-complete 仅在 raw_completion_queue 非空时映射，默认关闭。复用 v1 OAuth 用户和视频归属校验、RawCompletionRequests 与旧入口错误映射。
  - 内存集合、MemoryInbox 和假投递器验证成功及重放均返回 code=0、data=null，同一视频仅投递一次，任务停在 SUBMITTED，未启动消费者。未鉴权、无效令牌、未关联或不存在的用户、缺失或他人视频、视频已就绪、原片缺失或未就绪、关闭和只读预览均无入队或视频及文件变更。预览在初始化前返回 403。路由覆盖严格区分默认 404 和开启后未鉴权 401。
  - 新增 13 例与 test_scf_upload_credentials.py、test_route_coverage.py::test_openapi_contract_auth 离线合跑 27 passed，变更 Python 文件 Ruff 通过。未打包、未部署，M137 仍待真实验收。

- 2026-12-21 M137 OpenAPI 上传凭证离线回归（基线 8b34c7c5）。test_scf_upload_credentials.py 经 backend_scf.main_handler 模拟腾讯北京 SCF video-2022-backend，Host 为 serverless.oneclick.video。开启上传服务时先复现 8 例 404。POST /api/v1/videos/{videoId}/upload-credentials 仅显式注入 upload_objects 时映射，默认关闭。复用 v1 OAuth、视频上传者检查和文件上传服务，只按视频 rawFileId 校验文件归属并签发。当时 upload-complete 尚未映射。
  - 内存集合与假签发器验证成功字段、无效鉴权、未绑定或不存在的用户、视频及文件缺失或归属不符、关闭和预览。拒绝时均未调用签发器，预览在初始化前返回 403。新增 12 例与 test_route_coverage.py::test_openapi_contract_auth 合跑 14 passed，变更 Python 文件 Ruff 通过。全局 uv 缓存无法加锁，使用 uv run --offline --no-cache --no-sync 复用现有环境。宿主基线 1610 passed、1390 skipped 未全量复跑。未部署，M137 仍待真实验收。

- 2026-12-21 M137 OpenAPI 评论删除离线回归（基线 eaca65d0）。test_scf_comment_delete.py 用内存集合经 backend_scf.main_handler 模拟腾讯北京 SCF video-2022-backend，Host 为 serverless.oneclick.video。先复现开启评论写入时 6 例均为 404。DELETE /api/v1/comments/{commentId} 现复用 v1 OAuth 和评论写服务，仅 comment_writes 开启时映射，默认和显式关闭均为 404。
  - 评论作者或视频上传者可删除顶级评论，级联清除回复及关联点赞并扣减视频评论数，保留无关评论及点赞。其他用户、未鉴权、令牌未关联用户、用户不存在、关闭开关和只读预览均未改变假数据。预览在运行时初始化前返回 403。覆盖断言区分默认 404 与开启后未鉴权 401。
  - 新增 9 例与 test_route_coverage.py::test_openapi_contract_auth、test_openapi_users.py 离线合跑 67 passed，变更 Python 文件 Ruff 通过。宿主基线 1601 passed、1390 skipped 未全量复跑。仅内存模拟，未部署，M137 仍待真实验收。

- 2026-12-21 M137 CLI/OpenAPI 离线回归（基线 67edb64a）。仅模拟腾讯北京 SCF video-2022-backend，Host 为 serverless.oneclick.video。test_scf_rate_limit.py 用内存集合经 backend_scf.main_handler 真分派，复现 GET /api/v1/rateLimit/status 原返回 404，现接入既有 v1 OAuth 和限流存储。CLI api rate-limit-status 仅发送 token 头，即使值为有效访问令牌也缺少 Java OAuthInterceptor 要求的 Authorization Bearer，返回 401。单独 X-API-Key 同样无效，无效 Bearer 返回 401，停用应用返回 403。未改客户端或放宽权限。
  - 活跃应用凭有效 Bearer 可读，按 clientId、非空白 X-API-Key、来源 IP 依次选桶。HTTP 200 的 JSON 可按 client.py 的 code=0、data 解析，覆盖 allowed、minuteLimit、minuteRemaining、resetTime（当前秒加 60）、dayLimit、dayRemaining、retryAfter。状态查询只计算补充后的余额，不建桶、不额外扣减，既有请求限流开关不变。显式只读预览在初始化前返回 403。
  - 8 个新增用例与 test_route_coverage.py::test_openapi_contract_auth、test_openapi_rate_limit.py 合计 15 passed，变更 Python 文件离线 Ruff 通过。按 CLI 源码模拟请求并解析响应，未运行真实 CLI。宿主基线 1593 passed、1390 skipped 未全量复跑，未连接真实服务或数据库，M137 仍待真实验收。

- 2026-12-21 M102/M136 Android 离线回归（基线 5ad74902，test_scf_android_progress.py）。模拟北京 SCF video-2022-backend 的 Host serverless.oneclick.video，经 backend_scf.main_handler 真实分派及 Mongo 映射，集合全在内存。WatchViewModel 每 10 秒取播放器位置，WatchRepository 整除 1000，Gson 省略空 event。Java 和原后端仅用小写 playing 原值更新毫秒进度，Android 大写 PLAYING 导致匿名和登录两例 POST 成功后 GET 均无进度。现仅对 ANDROID_EXOPLAYER 的 PLAYING 在更新进度时将有效非负整秒转换为 Long 毫秒，原心跳保留，18987 ms → 18 → data.progressInMillis 18000，亚秒不可恢复。PAUSED 不覆盖，小写 playing 仍原值写入。
  - POST /heartbeat/add 后 GET /progress/getProgress 按 videoId + clientId 隔离匿名客户端，登录按 videoId + viewerId 跨客户端续播。显式只读预览在初始化前拒写（403）。新增 4 例与 test_scf_playback、test_backend_scf、test_backend_viewing_routing 离线合跑 14 passed、2 skipped（无 Mongo），变更 Python 文件 Ruff 通过。未改权限或默认开关，未连接云端，未验证真机播放器跳转，M102/M136 仍待验收。

腾讯云 SCF 北京（ap-beijing）已有函数 `video-2022-backend`，Python 3.12 Event，入口 `index.main_handler`，http Trigger，目标域名 `serverless.oneclick.video`。保留当前工作树历史名称。原 Java 服务、OSS 存储和转码链路保持不变。阿里云 FC 路径已停止采用，本文下方的 FC 配置、发布和域名步骤仅供历史追溯，不再执行。

- 2026-12-21 M102/M135 Web 离线补测（test_scf_playback.py）。以 serverless.oneclick.video 为模拟 Host，从 backend_scf.main_handler 进入真实应用分派和 Mongo 映射，运行时注入内存假集合。按 VideoPlayer 字段验证 start、heartbeat、隐藏页面 CLOSE_TAB 的 application/json Blob 普通及 Base64 事件。退出重放再次覆盖同一会话，结束时间可刷新，累计时长不相加，心跳数与历史最大进度保持。显式只读预览四种请求均在运行时初始化前返回 403。新增 3 例通过，与 test_backend_scf、test_backend_viewing_routing 合跑 10 passed，排除 2 个依赖隔离库的用例，新增文件 Ruff 通过。未发现需修复的兼容缺口，未改开关。未打包、未连接云端，未验证浏览器投递或真机，M102/M135 仍待验收。
- 以 `serverless/src` 为导入根目录，`index.py` 转到 `backend_scf.main_handler`。SCF 必须显式设置 `BACKEND_READ_ONLY_PREVIEW=true` 才进入预览。缺省或 false 沿用旧 SCF 行为，非法值直接报错。
- 预览要求顶层 `httpMethod=GET` 和明确的 `path`。仅开放 `/healthCheck`、`/healthz` 和 `/video/getPublicVideoList?skip=0&limit=1`（分页示例）。健康检查不初始化数据库。写请求、非 HTTP、混入任务字段及冲突路由返回 403，旧站 Host 返回 421。
- 2026-12-20 北京 SCF 显式只读预览解包冒烟逐项模拟 video.find、video.count_documents、cover.find、user.find_one 拒权（OperationFailure 13）。列表返回 HTTP 200、业务码 1、未知错误和空 data，响应及冒烟输出不含假敏感标记。双健康路径正常，仅使用一个预览客户端和预览库，每项恢复后同进程列表与基准一致。两文件离线定向 167 passed，Ruff 通过，仅用 fake，未验证云端权限。
- 2026-12-20 北京 SCF 只读预览在构造 Probe 前拒绝裸主机、错误协议、空主机（含多主机空项）和原始控制字符，固定报错 `Invalid preview MongoDB URI`。保留 mongodb://、mongodb+srv://、多主机、IPv6、转义凭据和查询参数。仅做本地基础检查，不解析 DNS 或完整校验 URI。SCF 解包冒烟使用假配置验证两条健康路径、列表失败时不回退通用库且不初始化客户端、恢复后列表可读。三文件定向 241 passed，离线 Ruff 通过，未部署或切流。
- 2026-12-20 SCF 只读预览在构造 Probe 前按本地 PyMongo 规则拒绝含空格、点、美元符、正反斜杠、NUL 或双引号的库名，保留 `$external` 特例。错误不回显原值。NUL 用字典测试，其余用假环境验证双健康路径不初始化客户端、列表拒绝非法库名且恢复配置后可读。现有 .venv 定向 244 passed，Ruff 和临时目录模拟解包冒烟通过，未部署。
- 2026-12-20 SCF 显式只读预览在解析封面地址前拒绝空白、ASCII 控制字符、DEL 和 ?、#，保留合法 HTTPS 端口与末尾斜杠。假配置入口及解包定向测试 235 passed，Ruff 通过，未部署。
- 2026-12-20 SCF 离线解包冒烟在通用 Mongo 假配置存在时逐项缺省三项预览配置，并验证非法、空、零及越界封面端口，均在构造 MongoClient 前报错且不回显假值。恢复完整配置后列表成功，定向 211 passed，Ruff 通过，未部署。
- 2026-12-20 本地假配置验证显式 SCF 预览列表在 Mongo 初始化前拒绝非法、空、零、越界封面端口及解析错误，错误不回显原值。现有 .venv 两组预览测试 207 passed，Ruff 通过，未部署。
- 2026-12-20 显式 SCF 预览列表允许省略 keyword，空串及中文字符串原样传递，非字符串在解码和初始化前返回 403，旧站 421 优先。离线解包冒烟覆盖对象值，仅用 fake，未部署。
- 2026-12-20 本地修复，仅显式 SCF 预览列表从 `queryString` 接收单值十进制整数，`skip >= 0`、`limit > 0`，沿用 int32 范围。缺失、畸形或混用查询来源在初始化前返回 403。解包冒烟覆盖 `limit=0`，仅用 fake，未部署。
- 2026-12-20 显式只读预览 GET 的 body 仅允许缺失、null 或空字符串。两条健康路径和合法分页列表遇到其他值均在解码和运行时初始化前返回 403，旧站 Host 仍优先返回 421。SCF 解包冒烟覆盖健康请求携带空对象和列表携带错误 Base64，仅用 fake，未部署。
- 2026-12-20 显式 SCF 只读预览的两条健康路径和列表均在解码和初始化前拒绝非字符串 Host / X-Forwarded-Host（忽略大小写，403），旧站字符串优先返回 421，缺 Host 和目标域名保持兼容。含离线解包冒烟，仅用 fake，未部署。
- 列表复用 PreviewApplication，仅使用 `V2_PREVIEW_MONGODB_URI`、`V2_PREVIEW_MONGODB_DATABASE`、`V2_PREVIEW_COVER_BASE_URL`。缺项即失败，无通用库回退。独立账号仅需目标库 video、cover、user 查询权限，封面使用公开 HTTPS 源。代码无法验证实际账号权限。
- 本次仅本地模拟事件和数据库。在 serverless 目录运行 `uv run --offline --no-sync python -m pytest tests/test_scf_preview.py tests/test_backend_scf.py`。未验证云端触发器、数据库权限或域名，未部署或切流。

### SCF 观看通知（2026-12-20）

- 非预览下，`index.main_handler` 经 `backend_scf`、`get_legacy_runtime` 进入共享运行时。变量名 `fc_watch` 也用于 SCF，无需另接发送器。
- 两个开关默认关闭。`ENABLE_WATCH_LOG=true` 注册 GET `/watchController/addWatchLog`。
  另需 `ENABLE_FEISHU_WATCH_NOTIFY=true` 和完整的 `VIDEO_FEISHU_APP_ID`、`VIDEO_FEISHU_APP_SECRET`、
  `VIDEO_FEISHU_CHAT_ID` 才发卡。卡片链接使用 `PUBLIC_BASE_URL=https://serverless.oneclick.video`。
  预览即使两项都开也在运行时初始化前返回 403，不写入、不通知。
- 请求和视频均 READY 时，按 videoId、sessionId、videoStatus 查重，以确定性 ObjectId 抵御并发重复插入。
  仅成功插入并取得自增后次数才发送。已有记录或重复键后确认已有记录时跳过计数和通知。插入后失败不会靠重放补发。
- 本地在 serverless 目录用现有 uv 环境执行以下专项回归，51 项通过。仅用替身模拟冷启动重放和重复键冲突，
  未验证真实并发、云端配置或飞书送达，未部署。

```sh
.venv/bin/python -B -m pytest -p no:cacheprovider tests/test_scf_watch_notify.py tests/test_fc_watch_notify.py \
  tests/test_scf_preview.py tests/test_backend_scf.py
```

### SCF Event ZIP 与离线验收（2026-12-20）

以下命令均在 `serverless/` 执行。只选择 `scf`，不运行旧发布脚本。

- 正式双构建用 `python -B release/check_reproducible.py --flavor scf`。要求包含本次修改的干净 Git 提交、Linux x86_64、CPython 3.12.12、uv 0.12.2。取 Git 白名单中的 `src/index.py` 放到 ZIP 根目录，同级放 `video_serverless/`，入口为 `index.main_handler`。复用 uv.lock 和 backend 依赖组，不含 deployment 组。构建需要获取锁定依赖。两次构建比较 SHA-256，分别核对清单、依赖和 Git 源码，解包冒烟后清理。
- 对已有可信候选目录（含 `payload.zip`）可单独离线执行 `python -I -S -B release/smoke_release.py --directory "$candidate" --flavor scf`。先用 `verify_release.py` 核对外部可信提交和摘要。冒烟检查解包路径、PyMongo、DNS、BSON 和 PyMongo 原生扩展、OSS SDK 和 AES。进程阻断网络连接，显式开启只读预览，仅模拟 Mongo。以目标 Host 验证两条健康路径和拒写不建库连接，验证非空 PUBLIC 分页、封面编码与查询失败业务码。预览开关仅在测试进程生效，正式运行仍须显式配置。
- 本机回归用 `python -B -m pytest -p no:cacheprovider tests/test_scf_release.py tests/test_release.py tests/test_backend_release.py tests/test_scf_preview.py tests/test_backend_scf.py`，需已有 dev、web 和 backend 依赖。macOS arm64 / Python 3.14.4 使用工作树源码和本机依赖，两次按相反输入顺序生成的 ZIP 摘要一致，隔离解包通过，移除入口或 DNS 模块时失败。离线回归 1304 通过、1440 跳过，另排除 12 个需监听本地端口的用例（沙箱禁止绑定，临时 mongod 也不可用）。Ruff 通过。
- **未实测 Linux Python 3.12 双构建和原生依赖兼容性**，没有可部署产物。未访问真实库、云函数、触发器或域名，未部署。

## 历史记录（以下全部为旧方案）

### FC 首次只读联调

集成 backend 发布默认向 FC 写入 `BACKEND_READ_ONLY_PREVIEW=true`。占位地址和触发器地址两次配置都生效，使用 v2 自定义域名或直接访问 FC 均受限。仅接受 true / false，非法值中止。直接启动集成运行时也默认预览，私有任务和完整后端需要显式关闭预览。P1 原型、Java 和旧域名不变。

| 预览允许的显式 GET | 行为 |
| --- | --- |
| `/healthCheck`、`/healthz` | 返回毫秒时间戳文本或 JSON 存活状态，不初始化运行时，不能证明数据库可用 |
| `/video/getPublicVideoList?skip=0&limit=1` | 沿用 PUBLIC 过滤、分页和计数，只读 video、cover、user，用公开封面源和编码后的对象键生成 URL。跳过身份解析、限流、请求日志和异常日志，失败沿用通用错误响应，冒烟需检查业务 code |

旧站 Host 仍返回 421。其他路径、HEAD、OPTIONS、缺失或冲突的方法和路径、混入任务或定时字段的 HTTP 事件在构建运行时前返回 403。直接事件即使未设 HTTP_ONLY 也拒绝。预览从 `backend_fc.handler` 经 `get_runtime` 进入 `PreviewApplication`，复用 `PublicVideoList.list_response`、`PublicVideos.page` 和原有响应。无需新增数据库写入、索引或迁移。

两次函数配置仅下发两个固定开关（预览和 HTTP_ONLY 均为 true）及以下三项，缺少任一项会在访问 FC 前中止。

- `V2_PREVIEW_MONGODB_URI` 和 `V2_PREVIEW_MONGODB_DATABASE` 必须使用独立账号，仅授权目标库 video、cover、user 查询。禁止复用旧站账号，不回退到 SPRING 或通用 Mongo 配置。程序不能从 URI 证明授权范围，上线前需核验实际权限。
- `V2_PREVIEW_COVER_BASE_URL` 指向已有的公开 HTTPS 封面源，仅允许源地址。须确认对象键可直接访问，不要为联调开放私有桶。ZIP 只验证地址组装，不验证资源可达性。

部署身份仅用于 FC 控制面。预览不装配 OSS 客户端、播放、转码、回调或飞书，也不需要相应密钥。发布环境需另行接入上述配置，本次未改工作流或云资源。ZIP 冒烟使用模拟 Mongo 验证两条健康路径、拒写、非空分页和查询错误，另以测试配置保留完整后端冒烟。线上列表冒烟要求 HTTP 200、业务码 0、数组 list 和非负整数 total。

### 关闭预览后的共享库风险

按当前集成发布默认装配核对，不能按 HTTP 方法判断只读。

- GET `/user/requestVerificationCode` 可保存验证码，`/user/submitVerificationCode` 可删除验证码、分配 ID、保存用户和令牌、初始化钱包。`/client/requestClientId` 和 `/session/requestSessionId` 新建记录。
- `/heartbeat/add` 无方法限制，带 JSON 的 GET 也可保存心跳和更新进度。POST `/playback/start`、`/playback/heartbeat`、`/playback/exit` 写播放会话，POST `/user/updateProfile` 更新资料，DELETE `/watchHistory/clear` 清历史（取决于触发器放行的方法）。
- GET `/cover/youtubeUploadFinishCallback` 独立于转码就绪保护，鉴权后可检查 OSS 对象并更新封面状态。关闭视频任务无法阻止该写入。
- 公开列表、搜索、分类、观看信息、播放清单等常规读取经过公共请求周期，可写 requestLog，异常可写 exceptionLog。`/file/access` 和心跳跳过 requestLog，仍不能据此放行。评论、点赞、订阅等可选写功能默认未开启。

**写入切换**须单独明确设 `BACKEND_READ_ONLY_PREVIEW=false` 后重新发布。这会恢复上述整组行为，包括封面回调。仅设置观看开关不会解除预览。确认共享库写入归属后再按下节开启观看记录和通知。当前仅做本地模拟验证，未核验线上环境变量或数据库权限。

## 非预览入口与开关

- 集成发布脚本 `deploy/execute_backend_release.py` 仍指向 dev 函数和 dev OSS 桶。backend 包走 `video_serverless.backend_fc.handler` → `backend_runtime.get_runtime` → `build_from_env` → `build_backend_application` → `viewing.watch_logs`。P1 的 `fc_handler.handler` 没有这条链路。
- 发布可显式设 `PUBLIC_BASE_URL=https://fc.oneclick.video`，同时用于播放、封面前缀和回调。未指定时沿用 FC 触发器地址。拒绝旧站基址和旧站 Host。发布固定 `BACKEND_HTTP_ONLY=true`，阻断直接恢复、扫描和计时事件。集成运行时另有下述就绪保护。
- 默认不注册观看日志。先确认 v2 客户端每次访问仅向一个后端发一次 GET `/watchController/addWatchLog`，再选择 `ENABLE_WATCH_LOG=true`。另需 `ENABLE_FEISHU_WATCH_NOTIFY=true` 和完整的 `VIDEO_FEISHU_APP_ID`、`VIDEO_FEISHU_APP_SECRET`、`VIDEO_FEISHU_CHAT_ID` 才发送。关闭通知开关可保留观看记录。不要输出环境、正文或响应。

## v2 播放密钥

- 仅非预览的集成 backend 发布需要 `V2_PLAYBACK_SIGNATURE_SECRET`。在受信密钥管理环境中一次性生成 32 个安全随机字节，保存为 64 位小写十六进制文本。每次发布和代码回滚都从同一条 v2 专用记录注入，禁止复用旧站或其他业务密钥。不要打印环境、函数请求体或密钥，也不要把值写入仓库或发布产物。
- 发布入口在访问 FC 前校验格式，缺失、含空白或格式错误会中止。发布端不回退读取 `PLAYBACK_SIGNATURE_SECRET`。仅将专用值原样映射到 backend FC 的这个运行时变量，两次函数配置写入使用同一个值。默认隔离原型无需配置。启用前需单独确认受信发布环境已接入注入。
- 首次接入若要保留未过期链接，由受信环境安全迁移当前独立的 v2 密钥。若无法迁移，切换新值与主动轮换一样会使旧签名失效。计划轮换时先暂停签发，等最后一批链接超过 5 分钟有效窗口，再更新密钥记录并发布，验证新链接后恢复。疑似泄露时立即更换并重新签发。当前只验单把密钥，常规发布不会延长链接有效期。

## 行为与边界

观看指打开页面。请求和视频均为 READY 才通知。按 videoId、sessionId、状态查已有日志，FC 对 READY 访问复用确定性 ObjectId 防并发重复。先插日志再取自增后次数，计数失败可能留下日志，重放不补发。Java 不使用相同的确定性 ID，同时打两端仍有竞态。缺失 sessionId 会合并访问。地区只读 ip_cache。通知在返回前同步发送，单次套接字超时 1 秒，无线程、重试或补偿。群内可见 IP 和 UA，仅限授权群。

## 视频就绪保护

- `build_from_env` 不装配原文件队列、LOCAL 扫描、云任务提交和恢复。即使解除 HTTP 限制，私有任务仍拒绝执行。`/video/rawFileUploadFinish` 和 `/transcode/cloudFunctionCallback` 不注册，在限流、日志及任务读写前返回 503。非预览模式的独立 YouTube 封面回调仍需鉴权，不能据此判断视频已就绪。
- `ENABLE_VIDEO_READY` 只能省略或设为 false。启用它或 `ENABLE_TASK_EVENTS`、`ENABLE_TASK_DEADLINES`、`ENABLE_PAID_TASK_GUARD`、`ENABLE_CLOUD_TASK_TIMEOUT_RETRY`、`ENABLE_YOUTUBE_RAW_HANDOFF` 均会拒绝启动。内部注入回调仅用于隔离测试，不能用于共享库。
- Java `VideoReadyService` 对非链接视频先将源对象转 IA 并保存文件存储类型，链接视频跳过此步。两者都按视频和上传者发布 `video.upload.completed`。隔离回调 `VideoReadyEffects` 复用 `RawFileStore` 和 `WebhookEventPublisher`，仅用内存替身验证，未接入运行时。尚无真实 IA 适配器或自动重试，发布失败后重放依赖原片存储记录，全部校验通过且 `storageClass` 精确为 `IA` 时跳过转 IA 和保存，仍按原契约发布，并发或保存前崩溃仍可能导致重复转 IA。LOCAL 先更新 READY 再回调，失败后重扫不会补发。旧云任务的 readyPending 也不能保证跨站互斥。
- 仅 OpenAPI 可恢复队列对 `video.upload.completed` 按事件、订阅配置 ID 和视频 ID 生成确定性 ObjectId。沿用 webhookDelivery 的 _id 唯一性和 majority 写入，单条 upsert 仅首次写入，保留原签名、时间戳、租约、重试进度及终态。部分写入失败向上抛错，重放按当时有效订阅补缺，新订阅也会入队。仅在记录保留期间去重，不覆盖历史随机 ID、直接发送、开发者通知或 Java 写入，不保证接收方只处理一次。未接入运行时，重放与投递恢复仅用内存替身验证。
- 开启前需证明 Java 与 v2 对任务互斥，覆盖入队、按 ID 消费、回调回退、扫描和重试。为 READY 转换及待处理事件提供原子持久化，按视频和步骤记录进度，验证并发、崩溃重放、链接视频及接收方幂等。当前未验证真实 Mongo、OSS 或 webhook。

## 切流前仍需核验

1. 核对实际 ZIP、Python 3.12 冷启动、FC 版本与触发器、v2 TLS 和访问日志，确认无定时器、自动迁移或默认数据写入。现有 dev 触发器匿名 GET/POST，需核对公开写路由及限流。确认常规发布前签发的 v2 链接在有效期内仍可播放。
2. 核实共享 Mongo 权限、事务、ID 分配和真实并发去重。确认 OSS 桶、封面路径、HLS、回调与前端请求均归 v2。创建和文件上传依赖尚未传入，就绪任务保持关闭。公开列表冒烟不能证明完整业务可用。
3. 核对流水线可选变量传递和群权限。用独立会话验证一条日志、一次计数、一张卡，重放、分片和失败不追加，飞书不可达时观看仍成功。全程保持旧站配置不变。

### 腾讯 SCF 观看事务

12 月 20 日的诊断见 tests/watch_increment_handoff.md。默认路径仍可复现写前失败后重放漏计。仅在非预览 SCF 已启用 ENABLE_WATCH_LOG、所有观看写入方统一且 Mongo 支持多文档事务时，显式设置 ENABLE_SCF_WATCH_TRANSACTION=true 并重建运行时。未修改发布配置。双 READY 新事件在同一事务插入原有稳定 _id 日志并递增计数。standalone 写入会报错，无非事务回退。历史残缺日志无法据此补计。

提交重试交给 PyMongo。最终结果未知时返回失败且不发飞书，后续请求沿用事件去重。提交成功后通知仍为尽力发送，进程退出或提交回执丢失可能漏发。

在宿主 serverless 目录运行专项测试，需要 PATH 中有 mongod。测试自行启动随机回环端口的临时单节点副本集，核对进程 PID，退出后清理，不使用外部 Mongo URI。未设置 RUN_LOCAL_WATCH_RS 时跳过副本集用例。

```sh
env -u MONGODB_URI RUN_LOCAL_WATCH_RS=1 uv run --offline --no-sync python -m pytest -v -rs tests/test_scf_watch_transactions.py tests/test_scf_watch_notify.py tests/test_fc_watch_notify.py
uv run --offline --no-sync ruff check .
```
