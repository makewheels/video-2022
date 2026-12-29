# Video 2022 Python 后端

## 当前入口

[启动与测试](../docs/development/README.md) · [架构与函数路径](../docs/architecture/README.md) · [部署与回滚](../docs/operations/README.md) · [迁移状态](../docs/plans/README.md)

开发与构建统一使用 Python 3.13.11。腾讯云 SCF 主函数的入口是 [index.main_handler](src/index.py)，请求经 [backend_scf](src/video_serverless/backend_scf.py) 交给 [backend_runtime](src/video_serverless/backend_runtime.py) 装配的应用。正式站仍由归档 Java 工程提供。创建任何 SCF 函数前必须关闭自动创建 CLS 和索引。

独立观看页函数 `video-2022-watch` 的入口与页面在 [watch/watch.py](watch/watch.py) 和 `watch/assets/`，运行时配置来自 `WATCH_CFG` 环境变量；它作为可重现构建的 `watch` flavor（入口 `watch.main`）与主后端一起在 CI 中构建、校验和冒烟。主后端在 `BACKEND_READ_ONLY_PREVIEW=false` 时装配完整后端，写路由由 `ENABLE_*` 开关显式控制。

## 历史原型与验收说明

以下按当时的实现与配置记录，早期 FC 命令只用于复现对应阶段。实际发布范围以当前入口为准。

状态：P1 原型，**不是生产后端**。需求：[迁移入口](../docs/plans/serverless-backend/README.md)。原 Java 服务、业务域名和媒体函数不受影响。

同一个只读应用提供两个入口：

- `video_serverless.fc_handler.handler`：FC 内置 Python，HTTP event → 响应映射，无 Web Server。
- `video_serverless.web:app`：FastAPI + Uvicorn，自定义运行时/代码包，不需要自建容器。

两种部署包分别使用基础依赖和 `web` extra；不能把带 FastAPI 的全依赖原型包当作已经精简过的生产 Handler 包。Python 版本必须选目标地域实际支持的版本并在相同 Linux 环境构建，不上传 Windows 本机依赖到 FC。

## S01 分层（2026-10-14）

稳定入口仍是上面的 Handler 和 `web:app`，实现按下列方向依赖：

```text
FC / ASGI 外壳 → 通用 HTTP Application → business.Prototype → ports.PublicVideoProbe
                        ↑                                        ↑
              bootstrap 配置/装配                  adapters.mongo 具体实现
```

- `business/` 和 `ports/` 不导入 HTTP、框架、云 SDK 或数据库驱动，只交换普通 Python 结果；依赖边界由测试检查。
- `application.py` 保留既有路由、鉴权、状态/正文与错误脱敏；`http.py` 只保留通用 Request/Response。FC event/Base64/response envelope 在 `adapters/fc.py`，FastAPI 在 `adapters/asgi.py`。
- `bootstrap.py` 按进程读取配置并在线程锁保护下装配一次应用；配置变更通过实例替换生效。Mongo 适配器只在首次读时加载驱动并建池，空请求和健康请求不连接数据库。
- 连接池配置与单条 PUBLIC 视频 ID 投影保持原型原值；Mongo 查询和配置不泄漏到公共用例。实例 ID/序号仅为进程内诊断。
- 目前只实现 Mongo；替换测试适配器不等于已实现 PostgreSQL。没有 OSS/任务用例，不创建空接口目录。

回归同时覆盖两个外壳、并发首次装配/连接复用、错误脱敏和依赖规则。完整构建 wheel 后，在已安装 wheel 上验证两个稳定入口并运行测试，防止只在源码目录能导入。具体结果见 [验收记录](../docs/plans/serverless-backend/verification.md)。

## 入口与权限

| 路径 | 行为 |
|---|---|
| `GET /healthCheck` | `ok <毫秒时间戳>`，沿用 Java 文本形式；无 Mongo 访问 |
| `GET /_prototype/empty` | 带鉴权的空请求，用于分离平台开销 |
| `GET /_prototype/mongo-read` | 带鉴权、只读一条 PUBLIC 视频的 ID 投影；不返回 ID、视频内容或连接信息 |

后两个入口要求环境变量 `PROTOTYPE_TOKEN` 和请求头 `X-Prototype-Token`；未配置或错误值拒绝。实例标识/调用序号只用于受保护诊断，不增加业务字段。未实现的原业务路径返回 404，不代理到 Java，不宣称完成迁移。

Mongo 配置为 `MONGODB_URI`、`MONGODB_DATABASE`，必须由取密系统注入。云端使用只读数据库用户；本原型不创建索引、记录、任务或用户。设置最小实例数 0，不通过监控请求保活；测试流量也会产生费用。

## 本地开发与测试

安装 `web` extra 和 dev 依赖；环境/缓存放系统任务临时目录并注册 cleanup，关闭字节码/pytest/ruff 缓存。仓库 `uv.lock` 是持久依赖清单，允许保留。

```text
uv sync --project serverless --extra web
uv run --project serverless --extra web pytest -p no:cacheprovider
uv run --project serverless --extra web uvicorn video_serverless.web:app --host 127.0.0.1 --port 9000
```

运行前将 `UV_PROJECT_ENVIRONMENT` / `UV_CACHE_DIR` 指向系统临时目录；以上命令不代表允许在源目录创建 .venv。

## HTTP 测量

本地新进程模块初始化对比：

```text
uv run --project serverless --extra web video-serverless-startup --count 20
```

每个样本使用全新解释器，分别统计 import 和进程总耗时；它不包含 FC 平台、数据库认证或网络，不能作为 FC 首次请求时间。

```text
uv run --project serverless video-serverless-benchmark https://PROTOTYPE_HOST/_prototype/empty --count 20
uv run --project serverless video-serverless-benchmark https://PROTOTYPE_HOST/_prototype/mongo-read --count 20
```

Token 从环境读取，不放 URL、命令参数或结果文件。输出 JSON 包含每次真实 HTTP 耗时、状态、错误率和实例调用序号；少于 20 个成功样本不报告 P95。失败请求不混入成功延迟统计。工具不跟随重定向，避免泄露 token 或测成其他目标。

`contracts/public-video-list.observed-shape.json` 是从现有线上公开列表取得的单样本字段类型基线，不含视频内容、ID 或签名 URL。null 只表示本样本为空，不能推断字段永远为空；完整接口契约和跨端兼容尚未验收。

实例首次被客户端看到不证明冷启动，进程序号也不包含 FC 平台创建时间；必须结合 FC 初始化日志、函数版本、内存/CPU、包大小、地域、网络和数据库配置确定冷启动样本。原型 Mongo 查询只测有代表性的基础读，不能替代视频列表、鉴权、签名或播放首帧性能验收。

## 部署边界

本阶段没有自动发布流水线，不修改生产配置。未来部署必须走 GitHub Actions，独立函数/环境、受保护入口、无常驻、有限并发；现有 Mongo 网络尚未验证，不能使用腾讯云私网地址假定 FC 可达。切流前仍需全量业务兼容和恢复验收。

CI 已增加独立原型测试任务，使用临时环境和隔离 Mongo 服务，不取生产密钥；本地未配置真实 Mongo 时该集成项必须显示 skipped，不能当作已通过。

## S02 Git 来源构建

正式构建固定 Linux x86_64、CPython 3.13.11、uv 0.12.2；macOS/Windows 只跑逻辑测试，不绕过运行环境检查。先提交所有修改，确保含未跟踪文件在内的工作区干净。工具只读当前提交的 Git 白名单，不把 `.env`、测试、媒体依赖或开发依赖放进产物。

Linux 上可运行 `python -B serverless/release/check_reproducible.py`：自动创建并清理系统临时目录，分别构建 Handler/Web 两次，比较 ZIP 摘要，验证源码与元数据，并在独立进程从 ZIP 冒烟 HTTP 入口及 BSON/Pydantic 原生扩展。忽略 site-packages，避免依赖已安装环境造成假通过。CI 独立 packaging job 构建真实 PR head，并纳入汇总门禁。

单包工具参数如下（`OUTPUT` 必须是系统临时任务目录下尚不存在的子目录，调用方负责注册清理）：

```text
python -B serverless/release/build_release.py --repo REPO --output OUTPUT --flavor handler
python -B serverless/release/verify_release.py --repo REPO --directory OUTPUT --expected-commit FULL_SHA --expected-sha256 TRUSTED_ZIP_SHA256
```

每包包含 `payload.zip`、`requirements.txt`、`manifest.json`。requirements 也放入 ZIP，manifest 依赖版本与包内 METADATA 对照；验证器须收到来自受控 CI 的预期提交和摘要，不能仅相信包旁自报值。manifest 不是数字签名。S02 仅构建/校验，不上传 OSS、不发布 FC；Linux runner 通过不能证明 FC/Debian 11 兼容，S03/S04 继续实测。

## S03 独立 dev 发布

发布入口 `.github/workflows/deploy-serverless.yml` 只接受 `master` dispatch，先核对该完整提交的最新 `build-and-test` success；不会跟随分支名构建另一个提交。新 SDK 放 `deployment` 依赖组，不进入 Handler/Web API ZIP。

范围固定为北京 `video-2022-dev-serverless-api`、`candidate`/`dev` 别名，以及`video-2022-prod` 的 `release-artifacts/serverless/`；没有生产目标、Mongo/VPC 或业务域名输入。现有 FC/OSS 部署身份通过 Actions OIDC 注入，运行函数只保存诊断 token/TZ，不获得云部署凭据。

`publish` 从干净 Git 构建 Handler，校验与隔离冒烟后上传不可变 OSS 内容键；回读同一 ZIP 字节传 FC，再下载 LATEST/发布版本核对 SHA256。candidate 冒烟通过后把同一版本晋级 dev；dev 验证/触发器/receipt 保存失败恢复前版。首次发布没有前版时删除仅本次新建的 dev alias，并明确没有旧版本可回退。

`rollback` 需要填写此前受控 Actions 摘要中的完整 `receiptKey`；键含 receipt SHA，读取后校验身份/摘要及当前 dev version，拒绝过期 receipt。恢复记录中的前版，回读 ZIP 与固定配置并实际冒烟。首次发布的 receipt 不提供不存在的旧版本。

HTTP 触发器限定 GET/POST、RAM `function` 鉴权、dev alias；应用诊断 token 仍保留。工具用 SDK InvokeFunction 做有限健康/空请求/拒绝请求检查，不进行持续保活。S04 才测实际 HTTP 调用、冷/热、原生依赖/Mongo 网络；未跑云端发布时不能称 S03 已验收。

## 集成后端 FC 入口（2026-12-02）

集成包的处理函数为 `video_serverless.backend_fc.handler`，装配根为
`backend_runtime.build_from_env(environ)`。集成发布使用 `deploy/execute_backend_release.py`，详见 [v2 并存交接](V2_HANDOFF.md)。
集成包从 backend 依赖组打包 boto3（S3 兼容协议）。回调事务要求支持事务的 MongoDB。

| 配置 | 用途 |
| --- | --- |
| MONGODB_URI、MONGODB_DATABASE | 业务库、任务收件箱和回调事务 |
| OSS_BUCKET、OSS_ENDPOINT、OSS_ACCESS_KEY_ID、OSS_ACCESS_KEY_SECRET | OSS 对象读写及签名 |
| PUBLIC_BASE_URL、COVER_ACCESS_BASE_URL | 后端对外 HTTPS 地址、封面对象访问前缀 |
| TRANSCODE_CPU_URL、TRANSCODE_GPU_URL、TRANSCODE_INVOKE_SECRET | CPU/GPU 异步媒体提交 |
| CALLBACK_SECRET | 校验回调头 X-Callback-Secret |
| BACKEND_TIMEZONE、SNOWFLAKE_WORKER、SNOWFLAKE_DATACENTER | 可选，默认 Asia/Shanghai、0、0；线上 Java 容器未设 TZ（时间字符串按 UTC 输出），腾讯云 SCF 函数设为 `BACKEND_TIMEZONE=UTC` 对齐，只读预览同样读取该变量 |

布尔开关取 true 或 false，默认关闭。支持 ENABLE_PUBLIC_COMMENT_READS、ENABLE_COMMENT_WRITES、
ENABLE_VIDEO_REACTIONS、ENABLE_SUBSCRIPTION_READS、ENABLE_SUBSCRIPTION_WRITES、
ENABLE_NOTIFICATION_READS 和 ENABLE_NOTIFICATION_WRITES。其余可选装配如普通创建、文件凭证、
头像写入、签名播放、观看日志及 LOCAL 封面/档位登记仍关闭。

原片完成请求持久写入 rawCompletionInbox，由消费端按投递代次认领。独立调用
`{"action":"recover"}` 或 FC timer 的 triggerTime/triggerName 加 JSON payload 可驱动扫描，
limit 默认 100，分别限制每个扫描器。返回 rawRecovered、rawConsumed、cloudScanned、
callbacksScanned（原片恢复变更数、实际消费数、两套云任务扫描行数）。
私有事件 `{"action":"local-scan","videoId":"…"}` 支持可选 fileId；
consume 事件需要 taskId、attemptId、deliveryCount。HTTP body 仅作为路由请求体处理。
运行前应安排独立恢复触发，原片正常投递也依赖消费；默认租约五分钟。
真实 MPS 查询和 on_ready 副作用尚缺，触及时显式报错。LOCAL 扫描可能已更新 READY，
重复扫描不会补发该副作用。封面 ACL、真实 FC 提交和生产定时器均未联调。

### M019 事件消费

**已实现。** `RawTaskQueue.submit` 将原片完整意图写入 `rawCompletionInbox`，
`RawTaskQueue.consume` 按 attempt、投递代次和租约认领，执行完成后记录 `SUCCEEDED`。
`RawTaskQueue.recover` 恢复可重投的原片任务，`CloudTaskCallback.handle` 与
`CloudTaskCallback.recover` 分别处理云媒体回执及恢复，`CloudTaskSubmission.recover` 扫描云任务收件箱。
已有私有原片消费入口每次要求调用方提供一条完整的投递身份，原片定时扫描也限制了单次处理条数。

**本次新增。** `TaskEvents.handle_event(event)` 可从单个或批量 ID 读取 `rawCompletionInbox` 中
的投递身份和载荷。传入 `{"taskId":"raw-completion-v"}` 或
`{"action":"task-accepted","taskIds":["raw-completion-a","raw-completion-b"]}` 即可消费已确认投递。
`{"action":"recover","taskIds":[...]}` 还可重投指定的可恢复到期意图。省略 ID 的 `recover`
或 `timer` 先处理到期原片任务，再消费当前可认领投递。原片扫描的 `limit` 控制 Mongo 游标每批取数，
一次调用遍历匹配的工作。集成 FC 的全局定时和恢复调用还会跑完两套既有云任务到期扫描。

定向调用返回 `processed`、`recovered` 和 `skipped` 的计数。缺行、状态不符或身份已经失效时
记录原因，跳过的投递保留原状态。原片消费通过持久写入 `SUCCEEDED` 确认完成，重放无需再次执行业务。
调用中断后，重投事件或独立恢复触发可处理剩余任务。已开始执行且结果不明的原片任务仍遵循既有死信协议，
执行租约到期后记录 `DEAD`，由人工核对已发生的副作用。

`build_backend_application(..., task_events=True)` 需要传入既有 `raw_completion_queue`
及 `task_event_worker`。集成 FC 可用 `ENABLE_TASK_EVENTS=true` 显式启用，默认关闭。
消费在单次调用中同步完成。恢复由外部定时或私有恢复事件触发，原片意图保存在既有 Mongo 收件箱。

## 腾讯云 SCF 发布、回退与只读预览（2026-12-26）

目标为腾讯云北京 SCF `Event` 函数 `video-2022-backend`（入口 `index.main_handler`），自定义域名 `https://serverless.oneclick.video`。与线上 Java（`oneclick.video`）并存，不改切流、不停 Java、不触发 Java 的 `.github/workflows/deploy.yml`。需求与设计见 [2026-12-26-tencent-scf-release](../docs/archive/requirements/2026-12-26-tencent-scf-release/README.md)。

### 只读预览环境变量

| 变量 | 说明 |
|---|---|
| `BACKEND_READ_ONLY_PREVIEW=true` | 开启预览门禁：仅放行 `/healthCheck`、`/healthz` 和带合法分页参数的 `GET /video/getPublicVideoList`；写请求与非白名单返回 403，遗留 `Host`/`X-Forwarded-Host` 为 `oneclick.video` 时返回 421 |
| `V2_PREVIEW_MONGODB_URI` / `V2_PREVIEW_MONGODB_DATABASE` | 专用只读 Mongo 连接与库名，不回退使用共享读写 `MONGODB_URI` |
| `V2_PREVIEW_COVER_OSS_SIGNING` | 默认 `false`；设为 `true` 时复用函数上的 `OSS_BUCKET`/`OSS_ENDPOINT`/`OSS_ACCESS_KEY_ID`/`OSS_ACCESS_KEY_SECRET` 生成 7200 秒 `https` OSS 签名封面 URL（私有桶必须开启） |
| `V2_PREVIEW_COVER_BASE_URL` | 仅 `V2_PREVIEW_COVER_OSS_SIGNING=false` 时使用的前缀地址（必须是 HTTPS 非业务主域） |

### 本地或受控环境运行发布工具（纯标准库）

凭据只从环境变量 `TENCENTCLOUD_SECRET_ID` / `TENCENTCLOUD_SECRET_KEY` 读取。制品须先经 `serverless/release/check_reproducible.py --flavor scf --expected-commit <SHA> --output <dir>` 生成并自带 `manifest.json`。

```bash
python3 -B serverless/deploy/tencent_scf_release.py --mode deploy \
  --release-dir <dir> --expected-commit <SHA> --backup-dir <备份目录> --receipt <回执.json>
python3 -B serverless/deploy/tencent_scf_release.py --mode rollback \
  --backup-zip <previous-xxx.zip> --expected-sha256 <zip的sha256>
# 预览配置默认 dry-run；确认后加 --apply-preview-config（V2_PREVIEW_MONGODB_URI 从环境或取密系统注入）
V2_PREVIEW_MONGODB_URI=... V2_PREVIEW_MONGODB_DATABASE=video-2022 \
  python3 -B serverless/deploy/tencent_scf_release.py --mode configure-preview --apply-preview-config
```

安全约束：目标函数/地域固定；CLS 日志集或主题非空时拒绝任何操作，更新后也会复查 CLS 仍为空；部署前保存不可变 `PublishVersion` 与旧 ZIP，部署后重新下载远端 `$LATEST` 包核对 SHA256 并做冒烟，失败自动恢复旧代码；回执只记录元数据和环境变量键名。

### GitHub Actions `deploy-scf.yml`

仅支持在 `master` 手动触发（`workflow_dispatch`），先校验该提交 `build-and-test` 门禁通过再构建可重现 SCF 包。发布使用 Infisical OIDC（身份 `322a3702-73a7-4bbe-8f55-ebd6376e15d4`）读取 `video-2022-secrets` / `prod` / `/tencent-scf` 下的 `TENCENTCLOUD_SECRET_ID` 与 `TENCENTCLOUD_SECRET_KEY`。**专用 CAM 子用户按 infra 约定为服务 slug `video-2022`（Uin `100056944612`，仅程序访问），挂最小权限策略 `video-2022-deploy`（仅 `video-2022-backend` 的 `GetFunction`/`GetFunctionAddress`/`UpdateFunctionCode`/`PublishVersion` 与中转桶 `video-2022-code-1253319037` 的 `PutObject`/`DeleteObject`/`PutBucket`/`PutBucketLifecycle`），仓库不把主账号 AK 写入 CI 取密路径。** 制品与部署前备份以 `scf-tencent-<run_id>` 构件保留 7 天，可用于手动回退。

大于内联阈值（Base64 19 MB，官方 `ZipFile` 上限 20 MB）的 SCF 包会自动走私有临时中转桶 `video-2022-code-1253319037`（北京，默认私有 ACL，前缀 `scf-release-staging/` 配置 1 天生命周期自动删除兜底）：上传后通过 `CosBucketName`/`CosObjectName` 触发更新，`$LATEST` 变为 Active 后立即删除中转对象，桶内长期保持 0 对象，不产生持续存储费用。
