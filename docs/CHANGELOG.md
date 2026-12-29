# 变更日志

## 2026-12-29 · 清理合成视频演示入口，S3 兼容改造进入分支验证

- 删除 /demo/* 和 video-2022-watch-demo，保留真实观看页和后端 API。
- [S3 兼容改造](plans/OSS改用S3协议-交接.md)覆盖后端、函数、工具和上传客户端。保留旧凭证响应，尚未上线。

## 2026-12-29 · 生产视频桶从 video-2022-dev 切换到 video-2022-prod

- 对象迁移：将 `video-2022-dev` 全部 949 个对象（1,454,101,309 B）服务端复制到 `video-2022-prod`，对象数、大小与 5 个分片对象的 CRC64 校验一致，1 个 `public-read` 封面的对象 ACL 同步；`video-2022-dev` 不删除，留作回退与测试用桶。
- Java 正式站：`application.properties` 的桶名与 `accessBaseUrl` 支持 `ALIYUN_OSS_VIDEO_BUCKET`、`ALIYUN_OSS_VIDEO_ACCESS_BASE_URL` 覆盖（默认仍为 dev）；`deploy.yml` 改从 Infisical `video-2022-secrets/prod /oss` 读取视频 OSS 凭据，并透传桶名与前缀（Infisical prod `/` 已写入 `video-2022-prod` 值）；`docker-compose.yml` 同步透传。
- 转码函数（阿里云 FC `video-2022-prod-transcode-cpu/gpu`）OSS 凭据切换为 `video-2022-prod` 身份；`deploy-functions.yml` 按部署目标环境读取 `/oss` 凭据。
- 腾讯云 SCF：`video-2022-backend` 的 `OSS_BUCKET=video-2022-prod` 与 prod 身份凭据；`video-2022-watch` 代码改为从 `WATCH_CFG.bucket` 读取桶名（默认 dev），`WATCH_CFG` 写入 prod 桶与 prod 身份凭据并重新发布函数包。三个函数 `ClsLogsetId`/`ClsTopicId` 保持为空。
- 线上 SCF 函数运行时仍为 Python3.12，只读预览门禁、Mongo 身份与路由未改；Tablestore 未动；Java 保持在线。

## 2026-12-29 · 文档重构、Python 3.13.11 统一与 Serverless 观看页入库（PR #331）

- 文档重构：`docs/` 统一为 architecture、business、api、development、operations、plans、decisions、archive 八个英文目录与中文主题文件名；`docs/README.md` 为唯一文档地图；新增 `scripts/check_docs_links.py` 检查相对链接、大小写与锚点（含 3 项单测）并接入 CI 代码质量门禁。同步 `routes.md`、`audit.md` 等代码与测试引用的文档路径。
- Python 3.13.11：`ai-agent`、`cli`、`test`、`serverless`、`transcode-worker` 的 `.python-version`、`requires-python`、`uv.lock`、CI/部署工作流、Dockerfile 与发布脚本统一对齐 3.13.11；SCF 构建目标改为 3.13.11。发布前校验函数 Runtime 与制品目标 Python 主版本一致，不一致直接拒绝。线上 SCF 函数仍为 Python3.12，需有权限账号升级运行时后再发布 3.13 制品（CI 子用户策略暂不含 `UpdateFunctionConfiguration`）。
- Serverless 观看页入库：`video-2022-watch` 的入口与页面资产入库 `serverless/watch/`，新增 `watch` 可重现构建 flavor（入口 `watch.main`，配置仍来自 `WATCH_CFG`），CI 构建、校验与隔离冒烟覆盖。新建 SCF 函数辅助方法显式设置 `AutoCreateClsTopic="FALSE"`、`AutoDeployClsTopicIndex="FALSE"` 并置空 Cls 字段。
- `deploy.yml` 的 `paths-ignore` 扩展：文档、根 Markdown、`llms.txt`、CLI、AI Agent、测试、媒体函数、脚本和其它工作流变更不再触发 Java 正式站部署；Dockerfile、`web/`、`archive/java/` 等变更仍触发。
- 未开启腾讯云 CLS；Tablestore 未动；Java 保持在线。

## 2026-12-29 · 归档 Java 并整理后端开发入口

- 两个 Java 模块移到 [archive/java](../archive/README.md)。调整 Docker、Vite、Maven 工作目录、CI 和契约样本路径。正式站运行方式不变。
- Serverless 开发环境升级为 Python 3.15.3。CI 增加 3.12.12、3.13.11、3.15.3 的交叉验证。当前 SCF 发布包继续匹配线上 3.12。
- 补充[文档地图](README.md)、[实际观看链路](architecture/README.md)、[迁移状态](plans/README.md)及[日志服务限制和回滚指引](operations/README.md)。

## feat: SCF 运行时装配头像 OSS/STS 路由并完成 M008 真实闭环（2026-12-27）
- PR #328（`f709c998`，SCF 版本 22，SHA256 `c84574a4…`）：`AVATAR_ROLE_ARN` 非空时用现有 `OSS_*` 构造 `OssAvatars` 并装配三条头像旧路由，未配置时保持 404；函数环境新增非敏感键 `AVATAR_ROLE_ARN`（共 20 键）。
- 真实 SCF HTTP + 独立测试库 `video_2022_avatarprobe` 完成创建文件 → 真实 STS 临时凭证（3 小时）→ 客户端直传 `video-2022-dev` → `avatarUploadFinish` 绑定 → `getMyProfile` 24 小时签名头像 GET 200；缺对象/缺文件 31、错用户 33、坏 role 34、删除后完成 31；测试对象/测试库/用户与本地凭据已清理，只读预览开启、CLS 空。
- 台账 M008 升为已交付：110/127（86.6%），剩余 17 项。详见[验收记录](plans/serverless-backend/deployment/tencent-scf-2026-12-26.md)。

## fix: 移除 OSS 生命周期过期规则，修复历史媒体 `NoSuchKey`（2026-12-27）
- 根因：`video-2022-dev` 生命周期规则含 37 天 `Expiration`（`video-2022-prod` 含 135 天），两桶未开启版本控制，历史原片/转码/封面对象已被 OSS 删除；线上 Java 与 SCF 均指向 `video-2022-dev`，`NoSuchKey` 不是迁移配置问题。
- 修复：从两桶生命周期规则移除 `Expiration`（保留 IA 转储与 `AbortMultipartUpload`），GET 回读确认；历史已删对象不可恢复，未擅自清理公开列表旧记录。
- 复验：用桶内仍存在的真实视频 `v_3068438100001168`（`watchId=2Y9X0N`，2 档转码、474 个 tsFile、真实封面）在独立测试库上经真实 SCF 跑通 getWatchInfo、封面签名 200、主/子清单、`/file/access` 302 → OSS 签名 200 与 Chrome/video.js 真播放（`readyState=4`、`currentTime=10.74s`、`error=null`），未上传临时分片；探针后环境恢复 19 键一致、只读预览开启、CLS 空，测试库/用户与本地凭据已删除。详见[验收记录](plans/serverless-backend/deployment/tencent-scf-2026-12-26.md)。

## fix: SCF 全量 query 参数还原、Java 旧 Long 兼容与 Web/CLI 真实云网络验收（2026-12-27）
- PR #324（版本 18）：按后端全部驼峰 query 参数生成 SCF 函数 URL 小写键还原表（补齐 `watchId` 等 15 项与 `[]` 后缀回退），新增源码覆盖测试；新增可选只读 `ENABLE_VIDEO_DETAIL`，仅装配 `/video/getVideoDetail` 供 Web 观看页使用，不放开管理/删除写路由。
- PR #325（版本 20）：`_long()` 兼容 Mongo 中 Java 旧 Long `{high, low, unsigned}` 文档，避免公开列表因历史 `duration`/`watchCount` 格式整页 `code:1`；严格校验键集合与类型，其他未验证 BSON 仍显式拒绝。
- 独立测试库 + 本机 Chrome 对真实 SCF 做 Web/CLI 端到端实测：首页、观看页、HLS 主/子清单与 `/file/access` 302 签名跳转、测试分片真播放、两路心跳、播放会话 start/heartbeat/exit（含 sendBeacon）、观看历史与 CLI watch 命令全部通过；签名 URL 有效期 7200 秒、私有桶未签名 403。探针后已恢复只读预览 19 键并清理测试库、用户、临时 OSS 分片与本地凭据；CLS 始终为空。详见[腾讯云 SCF 验收记录](plans/serverless-backend/deployment/tencent-scf-2026-12-26.md)。

## fix: 腾讯云 SCF 函数 URL 事件适配（2026-12-26）
- 兼容函数 URL 的 `queryString` 字符串形式，并对真实网关事件中全部小写的 query 键还原为 Spring MVC 驼峰参数名（`fileid`→`fileId`、`videoid`→`videoId` 等 19 个），`/file/access`、播放列表等路由在真实 SCF 可用。
- 真实函数 URL 事件不含 `requestContext`：客户端地址回退 `x-scf-remote-addr` → `x-forwarded-for`，`requestLog` 恢复记录真实 IP。
- 独立测试库非预览探针验收 M004（base64 事件体、302 签名跳转、错误码 31/35、非 GET 绑定错误）；版本 15（`66693057`，SHA256 `b8fbec47…`）部署后恢复只读预览，全程 CLS 为空。详见[验收记录](plans/serverless-backend/deployment/tencent-scf-2026-12-26.md)。

## feat: 腾讯云 SCF 发布/回退流水线与只读预览 OSS 封面签名（2026-12-26）
- 新增纯标准库 TC3 SCF 客户端与 `tencent_scf_release.py`（部署远端 SHA 校验、冒烟失败自动回退、只读预览配置与失败环境恢复，全程校验 CLS 关闭且回执不含密钥）。
- 新增手动触发的 `deploy-scf.yml` 并加入 Java `deploy.yml` 的 `paths-ignore`；只读预览新增可选 `V2_PREVIEW_COVER_OSS_SIGNING=true` 支持私有桶签名封面。详见 [需求](archive/requirements/2026-12-26-tencent-scf-release/README.md)。
- 只读预览运行时的显示时区改为读取 `BACKEND_TIMEZONE`（默认仍为 Asia/Shanghai）；对齐线上 Java 容器 UTC 时间字符串，影子对照发现 8 小时偏差后修复。
- Java `deploy.yml` 的 `paths-ignore` 增加 `docs/**`：仅文档/迁移台账变更的合并不再触发线上 Java 重建部署。
- 修复 SCF `PublishVersion` 响应字段读取（`FunctionVersion`），发布回执正确记录不可变版本号。
- SCF 大包中转桶改名为 `video-2022-code-1253319037`，遵循 infra `<slug>-code-<APPID>` 命名约定。
- 创建 CI 专用 CAM 子用户 `video-2022` 与最小权限策略 `video-2022-deploy`（仅 `video-2022-backend` 发布动作与中转桶操作），密钥写入 Infisical `video-2022-secrets` prod `/tencent-scf`；`deploy-scf.yml` 真实部署成功（run `51924678834`，版本 11）。
- 修复受限子账号初始化已存在的中转桶时 COS 返回 409 `BucketAlreadyExists` 导致大包发布失败的问题（同时容忍 `BucketAlreadyOwnedByYou`）。

## 观看事件通知（2026-12-16）
- Java 观看日志支持按配置异步发送[飞书群卡片](archive/requirements/2026-12-16-watch-notify/README.md)。

## 手机网页横片全屏（2026-12-16）
- 手机竖持播放横片时，点击全屏优先让播放器容器进入系统全屏并请求锁定横屏。视口仍为竖屏时，网页旋转画面和控件。安卓微信横片支持容器全屏，失败时回退网页全窗。

## 网页播放器全屏与触控（2026-12-15）
- 安卓微信内使用网页全屏，避免退出系统全屏后页面被放大。
- 播放器退出全屏后按视频比例恢复。手机进度条独占一行，按钮增大。播放页保留分享、评论和指定的播放列表，移除推荐与赞踩。

## 播放页按钮间距（2026-12-12）
- 手机上等宽排列视频操作，输入评论后显示提交和取消，至少两条评论时显示排序。

## feat: [M022] 未知受理的付费任务防重

- 隔离后端可显式启用 CPU/GPU 提交防重。断连或超时后等待核对，远端确认不存在达到上限后进入死信。详见 [M022 实现与验收](plans/serverless-backend/tasks/paid-task-guard.md)。

## 播放页布局优化（2026-12-12）
- 调整桌面和手机上的播放按钮、互动区、评论框及分享弹窗。播放页和推荐卡片在封面加载失败时显示备用背景。

## feat: [M061] 隔离 OSS 访问日志日期范围补采
- 显式启用后按 UTC 日期范围同步补采，响应逐日给出完成和失败状态。复用 M060 检查点并记录强制重跑原因。[M061 实现与验收](plans/serverless-backend/tasks/m061-oss-access-backfill.md)

## feat: [M060] OSS 访问日志分页采集与断点续跑
- 隔离后端可显式启用 UTC 单日采集，逐页列举日志对象并保存对象进度。详见 [M060 实现与验收](plans/serverless-backend/tasks/m060-oss-access-batches.md)。

## fix: 拆分视频存储与函数部署的 dev/prod 身份（2026-12-06）
- Lighthouse 后端和北京 CPU/GPU 转码函数使用 dev 视频桶凭据，FC 部署使用 prod 凭据。
- Serverless 隔离发布制品、清单及回执改存 `video-2022-prod/release-artifacts/serverless/`。
- 浏览器 E2E 使用 Playwright 1.58 支持的 Ubuntu 24.04，恢复主分支的发布门禁。

## fix: 退役 MPS 和 OSS 数据桶任务（2026-12-06）
- Java 云端上传统一使用自建 CPU/GPU 函数。重试耗尽后记为失败。Python 移除 MPS 提交、轮询与结果登记。历史视频继续读取既有产物。
- 移除访问日志和库存清单调度、手动日志生成入口以及数据桶配置。
- 函数流水线支持仅轮换 OSS 密钥并回读，复用现有镜像和日志配置。

## feat: [M067] Serverless 账单与报表读取
- 隔离后端新增按登录用户查询账单、账单详情及按扣费时间分页，保留存储金额精度。
- 对照既有计费生成与流量聚合，验证跨月边界、空区间、重复读取及账单归属。
## feat: [M036] 迁移云封面登记与 YouTube 封面回调
- 自建 COVER 回调校验封面产物，登记文件元数据、公开读 ACL 和 Cover 结果。重复回调保留首次完成时间。
- YouTube 缩略图搬运复用香港服务的异步文件契约。业务回调单独更新 Cover，保留旧 provider 的对象检查及重复回调语义。
## feat: [M120] 适配 OpenAPI v1 用户读取
- Python 后端接入当前用户与公开用户资料读取，沿用 OAuth 应用校验、旧业务码、手机号脱敏、公开字段和跨应用可读性。
- 回归使用 M046 响应样本，覆盖空 scope、未关联用户、其他凭据类型和应用失效。

## Python 原片上传完成（S10.d/e）
- 新增可选 HTTP 受理入口、OSS 流式 MD5、Mongo 去重链接和转码/截帧提交端口。生产异步受理与任务服务尚未装配。
## refactor: 移除 MD5 云函数，后端改为流式计算（2026-11-25）
- 删除 prod/dev `video-2022-*$get-oss-object-md5` 云函数及匿名 HTTP 触发器，公网扫描噪音归零。
- `FileService.getMd5` 改为 OSS SDK 流式读取对象并用 Spring `DigestUtils` 计算；移除 `Md5CfService`、`Md5CloudFunction`、`FileMd5DTO` 与 FC URL 配置，AUTO 上传去重行为不变。
- 删除 `Md5CfServiceTest`，新增 2 项 `getMd5` 单测；同步业务/测试/迁移审计文档。
## fix: [M010] 补列表搜索契约及旧BSON/参数兼容（2026-10-30）
- 真实旧MVC固定144组公开列表/搜索/分类HTTP及完整BSON，覆盖字面正则、Unicode/NUL、可见性/分类、排序分页/溢出、类型/缺失/null；保留显式null、字段顺序和Double位型，不手写预期或抹平坏数据。
- 修重复String参数逗号拼接、Spring字符串/Document/CSV tags与Long日期转换，明确null watch及非法空嵌套不再被真值判断当默认对象；极小Double/UTF16按实测兼容。只改本域私有适配/现有HTTP装配和可空tags类型，不改共享user mapper、公共数值格式器或业务规则。
- 实际Python相关165passed/0skipped、真实JDK46组全一致；同一144组对基线原Python代码实际31失败，现版全通过。Java契约/清理保护、门禁及最终head CI见[验证记录](plans/serverless-backend/verification.md)；已有各域概要不冒充本次全跑。
- #234已正常合并；固定90项现7交付、剩余83，不用样本/任务数重算25%粗估。无生产切流、真实云网络/签名验收、新字段/索引/依赖或收费资源，回退本PR代码/语料/文档不回写业务库。
## test: [M033] 固定旧云任务提交与回调契约（2026-10-30）
- 真实旧Java新增3个JUnit方法，固定提交60/当前MVC回调69/legacy与MPS34组，共163组完整类型BSON和调用时快照；CPU/GPU仅真实回环HTTP，媒体登记/规划/外部SDK明确mock，不生产重放、不提前标M034–M038完成。
- 生成后撤属性，七类新/旧相关用例一次23passed/0failures/0errors/0skipped，Checkstyle零违规；多键请求输入固定顺序，不改业务。中断响应不重放、快速回调不覆盖、登记租约/manifest getter及MPS未知受理/查询租约有实际证据，最终head CI另记本PR。
- 从已合并#233的`684f4e5f`继续，固定90项现6交付、剩余84；无运行时/依赖/模型/配置或付费资源变更，不以契约数量重算总体进度。
## docs: [M016] 固定任务受理与恢复协议（2026-10-30）
- 交付源码可审阅设计：完整意图、既有task/attempt/HTTP、每次deadline护栏、重复/乱序/ACK与崩溃矩阵。SUBMITTED不等于确认受理，MPS另有扫描/租约，未知付费请求不立即重发；不只保护首次提交或删除恢复来实现零空扫。
- 产品/有限保留/死信/费用及可能技术收件箱字段索引明确待实验/确认；无运行时代码、新资源或业务模型变更。已有Java2项/进程模型7项本次未重跑，实际文档/台账门禁与最终head CI记录于本PR，不把设计当M017–M023通过。
- 用户已授权17:00前分批验证后普通merge；#232终版CI成功后14:24合并为`a78813b9`。固定90项现5交付、剩余85，不以任务数换算总体进度或宣称真实FC上线。
## feat: [M027] 迁移LOCAL内部产物扫描登记（[PR #232](https://github.com/makewheels/video-2022/pull/232)，2026-10-30）
- #231已按用户授权合并；继续迁移真实LOCAL完成方法的侧车/校验/签名清单/全前缀/分片/Transcode登记前缀，显式内部工厂，不安装半条完成HTTP或提前READY。
- 69组真实旧内部方法/完整BSON及调用/ID顺序，固定样本重放和相关Java8passed；新增Python85项，不重叠相关回归314passed/0skipped，Ruff/架构/500行通过。完整CI见本批PR当前head；真实OSS/FC/设备未验。
- 保留原字段/默认值、Long大小、历史/重复分片、有序批插入的部分失败与Java码率；侧车getter补固定Fastjson的HashMap顺序/UTF16兼容，增强原69例并实际对照249组。无新字段/索引/任务或业务重试；已知可选读取错误warn，坏JSON/未知编程错误上抛，SDK媒体对象读取后关闭。
- 固定90项台账完成数4、剩余86，本批待合并；M028/M019完整完成及可靠副作用仍待做，不继续细拆编号，不据任务数重算上线比例。
## feat: [M030-M032] 迁移订阅增删与通知查询/已读状态（2026-10-30）
- 新增六个旧HTTP入口的普通能力、现有Mongo适配及三个独立、默认关闭的隔离开关，共用身份/同步日志；生产入口、业务模型和客户端用法不变。
- 86组真实旧HTTP/完整BSON，实际Java16项通过并再次重放固定样本；新增Python102项，相关回归及补验分批跑通，最终通知/HLS/架构121passed/0skipped/1既有warning。控制字符/NBSP旧样本修复前实际失败，改用共用Java trim原样规则后通过。Ruff/架构/500行及文档台账检查通过，完整CI见本批PR当前head，真实FC/实机未跑。
- 保留订阅记录/独立计数的部分失败、Long计数、通知旧可选身份/JSON/null/分页和read窄写；不新增原本未调用的通知生成、鉴权规则、队列或云资源。
- 剩余工作固定为M001–M090任务台账，列交付物/验收/依赖/状态，不再扩字母子号；三项已随[#231](https://github.com/makewheels/video-2022/pull/231)合并，当时基线余87项，不据任务数重算工作量百分比。
## feat: [S15.b.1] 迁移登录用户的订阅状态与列表读取（2026-10-29）
- 新增普通Python读取能力、现有Mongo适配及默认关闭的显式HTTP装配；复用身份/同步日志，不安装订阅写入或改变生产入口。
- 26组真实旧HTTP/完整BSON，实际Java2项/0skipped；Python新增29项、相关回归共108项/0skipped，Ruff/Checkstyle/500行/空白通过。真实FC/全端未跑，当前head完整CI以本批PR为准。
- 保留登录先于绑定、类型敏感引用、原排序/分页和零/负limit不限条数；每次请求验证业务文档完全不变，回退无需迁库。
## feat: [S15.a] 迁移视频点赞点踩与公开状态（[PR #229](https://github.com/makewheels/video-2022/pull/229)，2026-10-29）
- 新增普通Python赞踩能力、现有Mongo适配及显式隔离HTTP装配；保留旧身份/参数、toggle、整文档保存和独立计数失败顺序，默认/生产入口不变。
- 56组真实旧HTTP/BSON黄金样本；本次实际Java12项、本机Python相关域180项、Ruff/Checkstyle/500行/空白门禁通过。实现提交CI完整Python1400项、Linux来源/可重现包和必需检查通过，API/浏览器E2E按条件skipped。
- 真实FC和各端实机未跑，未自行合并或切流；收尾文档后的完整门禁以PR当前head为准。

## feat: [S09.i] 09/14 IP查询与Mongo缓存适配（2026-10-16）

- 保留IPv6键、缓存存在复用、result扁平及Decimal/null序列化，查询/存储/供应商分离。
- Java10项、完整Python581项及门禁通过；TTL仅metadata，供应商全替代，生产/FC未验。

## docs: [S00] 固定阶段编号与可见任务总表（2026-10-16）

- 总表展示25大阶段序号，S09固定14个子任务及PR/状态/剩余项；#200–#207补齐任务编号。
- 计划指向唯一看板，去除重复/过时S09状态；不编造全项目PR数量或上线百分比。

## feat: 迁移观看日志与计数普通能力（2026-10-16）

- 保留Int64增数、两次IP、实际ID/status和部分失败不重放；递归保留IP JSON类型。
- 旧HTTP9项、完整Python564项及原架构门禁通过；具体IP/缓存与HTTP/FC仍未完成。

## test: 固定观看日志与计数HTTP故障基线（2026-10-16）

- 真实MVC/Mongo6项覆盖身份/空session去重、status差异、BSON Long与两次IP失败的部分写入。
- Checkstyle与门禁通过，不修改运行代码或生产数据。

## feat: 增加进度与观看历史显式HTTP能力（2026-10-16）

- 复用身份/同步日志，4份旧Java完整响应固定日期与null，新增11项ASGI/Mongo验证。
- 完整Python552项与门禁通过；既有入口未改变，真实网络/FC仍未验。

## feat: 迁移观看历史读取与清理普通能力（2026-10-16）

- 保留逐日志分页、重复/失效视频、null viewer、两小时签名及单次清理语义。
- 旧HTTP5项、完整Python541项及门禁通过；仅隔离库，无生产清理或入口装配。

## feat: 迁移播放会话与累计时长普通能力（2026-10-16）

- 增加start/heartbeat/exit端口、用例和Mongo适配，保留旧覆盖/null/计数回绕与不重试语义。
- 真实旧HTTP6项、完整Python529项及门禁通过；未装配生产入口。

## feat: 迁移完整心跳存储与进度组合（2026-10-16）

- 保留Decimal128/Long/日期/指定ID及先心跳后进度的部分写入，不新增身份规则或业务重试。
- Java旧HTTP14项、完整Python516项通过；仅随机隔离库，尚未装配生产HTTP。

## feat: 迁移普通续播进度与Mongo读写（2026-10-16）

- 保留小写playing、viewer优先、null省略、BSON Long及整文档替换，不新增重试/唯一索引或改原client。
- 真实旧HTTP/BSON与隔离Mongo验证；尚未接入心跳或生产HTTP入口。

## test: 固定旧心跳与进度HTTP契约（2026-10-16）

- 真实MVC/隔离Mongo验证状态大小写、身份选择、部分持久化和绑定错误；不修改运行代码。

## docs: 分类后端迁移文档并集中总体进度（2026-10-15）

- 根目录收敛为五个入口，主题契约按业务/部署/HTTP分类；修复相对链接并保留历史证据。
- 新增S00–S24状态总览，区分转码上线与业务后端迁移；清理两个已覆盖远端分支及过期本地引用。

## test: 任务提交持久化故障与对象重建（2026-10-15）

- 真实Mongo证明认领前中断可恢复同attempt、派发后重建不重复提交。
- 两项通过，无Spring调度、无真实云受理或新增生产机制。

## feat: 文件重定向纯用例与只读Mongo适配（2026-10-15）

- 保持时间/HMAC/key查询/三小时签名顺序与旧字段查询语义。
- 新增21项，完整Python486项通过；无HTTP、后台工作或计费装配。

## test: 文件访问重定向与异步日志契约（2026-10-15）

- 固化302 JSON正文、三小时预签名、参数/时间/签名错误与缺文件调度顺序。
- 真实隔离Mongo证实异步日志缺请求上下文，访问日志/费用不落库；只记录不改变收费规则。

## ci: 按变化构建Worker原型GPU镜像（2026-10-15）

- 无关业务/文档PR不再重新编译FFmpeg原型镜像，相关变更与手工运行继续验证。
- 增加Buildx跨运行层缓存，保留Worker/函数测试和镜像编码器/导入检查；不改线上函数发布。

## fix: 阻止云函数提交断连后的隐式重放（2026-10-15）

- 真实回环HTTP复现旧缓冲POST发送两次，改为逐连接固定长度流式发送，不自动跳转或重投。
- 保留异步调用字段、UTF-8 JSON、超时及任务恢复语义，无新增云任务或预算消耗。

## feat: 统一隔离后端播放路由（2026-10-15）

- 成对显式配置后复用用户身份和日志装配观看信息/HLS；未提供时保留原有路由集合。
- 真实隔离Mongo完整Python465项通过，无生产入口变更。

## docs: 夜间验收与恢复清单（2026-10-15）

- 汇总已交付能力、实际失败/阻塞、未装配与剩余验收，保存截止前安全恢复顺序。
- 记录#176必要CI通过并合并；不把能力库/测试组合称为FC上线。


## test: S06.f2 更新资料隔离HTTP组合（2026-10-15）

- 测试专用POST链路组合鉴权/JSON/资料写入/同步日志，固化失败顺序和实际写入次数。
- 完整Python297项通过，15项新增；不修改现有入口或生产资料。


## feat: S06.e3 资料JSON解码能力（2026-10-15）

- 保留旧标量转换/数字词法/重复字段顺序，拒绝旧HTTP已证实的容器和尾随内容。
- Java10项、完整Python282项通过；只覆盖已验UTF-8，不装配生产更新入口。


## test: S06.f1 资料读取隔离ASGI组合（2026-10-15）

- 测试专用HTTP链路组合元数据/鉴权/资料读取/同步Mongo日志，对照5份旧Java响应及拒绝/日志失败边界。
- 完整Python264项通过；签名仍替代，未修改现有入口或宣称FC验收。


## test: S06.d7 特殊header日志兼容（2026-10-15）

- 真实旧HTTP验证含点header日志失败仍保留业务成功，$前缀header可以落库。
- Java5项、完整Python255项通过；更新固定失败诊断，未装配生产入口或修改Java运行逻辑。


## feat: S06.d6 同步Mongo请求日志适配（2026-10-15）

- 复用惰性provider，一次日志插入，保持旧BSON字段/数值类型与缺失形状。
- 仅隔离库验证，未装配入口；日志失败保留响应和业务写，不重放业务。


## test: S06.e2 资料更新 JSON 绑定基线（2026-10-15）

- 固化旧HTTP整数/布尔转字符串及未知字段忽略，容器/非法正文失败且不更新资料。
- 真实Spring/隔离Mongo8项与Checkstyle通过；未改运行逻辑或装配Python业务路由。

## feat: S06.e1 资料更新用例与 Mongo 适配（2026-10-15）

- 保持UTF-16长度、双字段替换/null和旧ObjectId更新语义，仅改昵称/简介/updateTime，不upsert或重试业务。
- JavaHTTP14项+Mongo6项、完整Python247项通过；写入仅隔离库，未装配生产HTTP或双写。

## feat: S06.d5 普通请求生命周期与日志端口（2026-10-15）

- 未装配生命周期保留身份/鉴权顺序、旧401、同步日志与日志失败响应边界，局部值不泄漏跨请求身份。
- Java黄金HTTP11项、完整Python235项通过；无具体日志存储、生产路由或FC验收。

## test: S06.d4 请求日志持久化故障语义（2026-10-15）

- 真实Spring/隔离Mongo指定方法异常注入3项通过，确认日志失败保留响应/业务写及旧日志上下文残留。
- 仅固化故障边界，未改运行代码；测试清理残留，不操作生产日志或制造真实数据库故障。

## feat: S06.d3 ASGI 多值请求元数据采集（2026-10-15）

- 新增未装配转换器，保留重复header/query、原编码URI与peer；未知元数据/未验证表单合并明确失败。
- 实际TestClient及完整Python225项通过；现有入口与FC未变，不代表完整HTTP/真实网络验收。

## feat: S06.d2 多值请求元数据与局部身份（2026-10-15）

- 新增普通不可变请求元数据/身份解析能力，保留重复首值/空值，不缓存跨请求身份；不改变现有入口。
- Java真实HTTP7项及完整Python217项通过，确认旧空header仍查空token；未装配完整鉴权或同步日志。

## test: S06.d1 HTTP 身份上下文与日志契约（2026-10-15）

- 真实隔离HTTP6项验证token首值、鉴权拒绝不落日志、正常/异常状态记录及上下文清理、日志排除路径。
- 明确旧日志原始headers/query未脱敏，全部合成样本；未改日志/鉴权规则或Python运行代码。

## feat: S06.c3 头像文件 Mongo 只读适配（2026-10-15）

- 保持旧file集合/ID/key读取行为，复用惰性连接池，不加过滤、不写库、不接OSS。
- Java真实Mongo5项及完整Python201项通过；4份资料/频道黄金组合已读真实user+file，签名仍替代，HTTP尚未装配。

## feat: S06.c2 资料与频道纯读取用例（2026-10-15）

- 保留动态头像24小时签名/旧URL回退、本人资料凭据清空和频道8字段/null计数语义，普通端口不接平台或数据库类型。
- Java黄金HTTP9项及新5份夹具对照通过，完整Python193passed；未装配HTTP或真实头像存储/签名适配器。

## test: S06.c1 资料与头像 HTTP 契约（2026-10-15）

- 固化UTF-16长度/缺失清空、频道头像签名与回退、上传凭证和完成顺序；真实隔离Mongo/HTTP6项及Checkstyle通过。
- 记录现有三个头像路由缺token拦截器登记的实际匿名行为；未修业务、未执行生产请求或实际STS/OSS。

## test: 修复频道状态等待的多匹配歧义（2026-10-15）

- 加载提示和错误toast可同时存在，浏览器测试按任一可见状态等待，避免or_触发strict mode；保留原10秒超时和候选状态。
- 仅测试定位改变，不修改频道UI、接口或鉴权。

## feat: S06.b2 旧用户 Mongo 只读适配器（2026-10-15）

- 保留缺失/null、ObjectId查询及已验证字段转换，复用惰性连接池和UTC解码，不创建索引或写库。
- 完整Python176passed，真实隔离Mongo对照4份Java黄金响应；未装配HTTP，其他BSON类型/生产网络仍为门槛。

## test: S06.b1 旧用户 BSON 读取契约（2026-10-15）

- 隔离真实Mongo验证缺失与null、String/ObjectId查询、数字转换及token类型敏感性；3项集成测试与Checkstyle通过。
- 只新增Java基线与适配矩阵，不修改业务，不代表Python数据库适配器或云端网络通过。

## feat: S06.a 旧用户读取纯用例与 Java 黄金响应对照（2026-10-15）

- 新增普通值读取端口/不可变快照、旧token与公开ID用例及Result编码；保留13字段/null/UTC日期，公开返回清空token而不改原凭据。
- 4个真实隔离Java HTTP固定响应与Python逐字段对照通过，完整Python165passed/Mongo1skipped；未装配数据库/业务路由，不代表生产或FC用户API已迁移。

## test: S05.f 生产登录判定与 TTL 索引夹具（2026-10-14）

- 真实配置绑定和隔离HTTP验证prod拒绝111、正确码清码；回读实体注解生成的手机号唯一/600秒TTL索引。
- 3项集成测试与Checkstyle通过，强制回环测试库；不声称TTL删除时机或FC生产配置已验证。

## fix: S03.b OSS 不可变上传前提与最小权限配置（2026-10-14）

- 上传前严格检查原始bucket versioning XML，拒绝启用/暂停/未知或读取失败，避免禁止覆盖头失效；修复锁定SDK漏掉namespaced状态带来的判断风险。
- 候选role仅bucket版本状态读取及dev前缀GetObject/PutObject，trust限定数据用户；仅配置/本地保护，未应用IAM、未部署或真实回退。

## test: S05.e 登录与观看身份真实 HTTP 夹具（2026-10-14）

- 真实隔离 Mongo/完整 HTTP 固化验证码复用与消耗、错误码、旧token轮换、钱包余额保留、公开用户凭据脱敏、401及身份持久化。
- 6 项集成测试与 Checkstyle 通过，未调用真实短信或生产登录；生产判定/TTL清理/并发仍待独立验收。

## docs: S05.d 登录与观看身份契约台账（2026-10-14）

- 核对六个公开入口、验证码 Mongo TTL、非生产绕过前提、旧 token、钱包与请求副作用，以及各端调用和存储寿命。
- 纠正 API 文档 Redis 描述，记录 iOS 初始化路径差异/动态验收缺口；未改登录或新增认证规则。

## test: S05.c 公共列表真实 Java HTTP 夹具（2026-10-14）

- 完整 HTTP/拦截器和隔离 Mongo 核验分页、字面搜索、可见性、旧 token、日期/null/历史链接与日志副作用。
- 固化缺参 HTTP200+code1、limit0 无限、负skip 第一页及嵌套对象默认值；5 项集成测试和 Checkstyle 通过，不改变业务或调用生产服务。

## feat: S05.b 离线 HTTP 响应脱敏对照（2026-10-14）

- 比较受控旧/新 HTTP 夹具的状态、Content-Type、字段、类型、空值和顺序；只有限归一化封面签名动态值，保留对象与身份变化。
- 输出只含差异位置，不含响应值/输入路径；25 项回归、Ruff 和 500 行门禁通过，不请求生产、不代替 Java 动态/签名验收。

## docs: S05.a 公共视频列表契约台账（2026-10-14）

- 核对 Java 参数/过滤/排序/字段映射和 Web、CLI、Android、iOS 调用，记录 token、日志副作用及动态验收缺口。
- 明确保留字面搜索、PUBLIC 非 READY、空值/历史链接和现有频道客户端筛选；不改生产接口，离线对照工具留下一小阶段。

## docs: 接续 S03 工具合并与云端验收（2026-10-14）

- #149 最新 CI 全部必要检查通过，Linux 原型 107 项通过；记录 merge、PR E2E skipped 和 master 发布门槛。
- master CI 含 API/浏览器 E2E 实际通过，Actions 首次发布因 OSS 身份无写权限失败；记录 RAM 只读证据、FC 未创建、回退未执行及 S05 接续，不把工具测试冒充云端验收。

## feat: S03 隔离环境发布与可验证回退工具（2026-10-14）

- 新增 master/CI 限定的独立 dev 发布 workflow，固定函数/OSS 前缀；不可变对象回读、FC ZIP 摘要回读、同版本晋级及可信 receipt 回退，不提供生产参数。
- 发布 SDK 单独锁定，不进入 API ZIP；运行函数不注入生产 Mongo/部署凭据。mock 回退与真实 SDK 请求序列化测试、本地 103 passed/真实 Mongo 1 skipped 通过，Linux/实际云端结果另记。

## feat: S02 Git 来源与可重现 Linux 构建（2026-10-14）

- 完善干净 Git 白名单构建、双入口分包、可信摘要校验；requirements 绑定 ZIP，依赖清单对照包内元数据，拒绝危险或损坏 ZIP。
- 增加篡改/脏树/白名单/固定 ZIP 等回归，接入独立 Linux 双次构建及隔离入口与原生扩展冒烟门禁；Linux 实际 79 项通过（含隔离 Mongo），双包可重现和入口/native 冒烟通过；验收见 Serverless 需求目录。
- 本阶段不部署、不上传 OSS、不修改生产 Mongo；回退到 S01 不涉及业务数据。

## chore: 保存 S02 构建来源工具草稿与交接（2026-10-14）

- 按用户要求暂停实现，保存 Linux 构建、产物来源验证与双入口冒烟工具草稿；尚未测试或接入 CI，不构成 S02 完成，不用于发布。
- 更新接续记录：S01 #147 已合并及实际 CI 证据、S02 完整性待办、恢复命令、官方依据和回退点；生产与 Mongo 保持现状。

## refactor: S01 Serverless 原型分层与可替换端口（2026-10-14）

- 将既有 Python 原型拆为纯用例/能力端口、通用 HTTP、FC/ASGI 外壳、Mongo 适配器及配置装配；保留两个启动入口与原型响应，不添加生产业务接口。
- 原型本地安装 wheel 后 43 项通过、真实 Mongo 1 skipped，新增边界/并发/双外壳成功失败与媒体响应回归；更新设计、验收和 17:00 截止的接续记录。CI 结果以实施 PR 最终检查为准。
- 本轮没有发布 FC、改 Mongo、切流或实现未来 PG/第二云；后续进入 S02 Git 构建来源。

## fix: 清理 CI Action 与前端 lint 警告（2026-10-14）

- 上传/下载产物及缓存 Action 升级到声明 Node.js 24 的版本，覆盖 CI、部署和发布流程。
- 拆分 Web/控制台页面状态与视图、聊天流解析和播放器快捷键处理，修复 Hook 依赖；保持接口、页面内容和业务流程。Web 与控制台 lint 0 警告，CI 使用 `--max-warnings 0` 防止回归。
- 本地系统临时目录中实际通过前端 51 项测试、两端 TypeScript/Vite 构建；新增分块 UTF-8/SSE 和键盘回归，修正现有测试的异步等待。全流水线实际结果及其他日志警告见 [警告清单](archive/reviews/2026-10-14-ci-warnings.md)。

## fix: 升级 pnpm Action 的 Node.js 运行时（2026-10-14）

- CI 与部署流程的 4 处 `pnpm/action-setup` 从 v4 升级到 v5，使用其 Node.js 24 运行时，消除 Node.js 20 弃用警告；pnpm 10、应用 Node 版本和锁文件保持不变。

## docs: 拆分 Serverless 子阶段并明确可迁移与 Git 来源（2026-10-14）

- P0–P4 细分为 S00–S24，小阶段、多 PR 和持续接续记录适应额度中断；更新原型 CI 17 项实际通过与生产未验证边界。
- 明确外壳/业务/云及数据库适配隔离，当前只实现阿里云与 Mongo，不承诺未来换云/换 PG 零成本。
- Git 唯一自研源码，CI 单向构建并经 OSS 产物发布 FC；整理官方依据与选型取舍。分层和新发布链路仍为后续阶段，本次未实施。

## feat: Serverless API 隔离性能原型（2026-10-14）

- 新增共用应用的 Python FC Handler/FastAPI 入口及只读鉴权诊断、HTTP/新进程初始化测量工具，不接生产流量、不替代业务接口。
- 本地 16 项测试通过、真实 Mongo 集成 1 项 skipped，记录真实公开列表字段形状；新 CI 使用隔离 Mongo，实际结果另记。
- 本机模块初始化对比支持优先验证 Handler，但不代表 FC 冷启动或 Mongo 网络性能；Infisical 登录过期，云端验证尚未执行。

## docs: 落实 Serverless 方案后续确认（2026-10-14）

- 本轮继续使用现有 MongoDB，未来 TableStore 迁移不纳入范围；不将保留数据库产品理解为授权迁库或采购。
- 响应越快越好，通过真实冷/热请求、数据库连接和播放体验验证；未采用建议的 P95 数字门槛，不再要求用户选择毫秒值或框架。
- 同步需求、候选设计、实施计划和验证记录，业务及用户用法保持一致；本次仅更新文档。

## docs: Python 后端 FC 迁移可行性与兼容审计（2026-10-14）

- 按 Controller、业务调用、后台执行和定时入口盘点迁移边界，记录播放协议、财务幂等、可靠恢复、Mongo 网络、批处理和 YouTube 长任务门槛。
- [需求文档](plans/serverless-backend/README.md) 明确迁移前后业务及用户用法必须一致；候选设计和阶段计划不代表实现或部署。
- 本次只交付文档和静态检查；Python FC 性能、兼容、云端业务及费用尚未实际验证。

## docs: 需求目录统一使用年月日（2026-10-14）

- 五个既有需求目录补齐为 `YYYY-MM-DD-<feature>`，按首次引入 Git 的日期命名，保留正文中的历史日期和业务状态。
- 同步需求索引、贡献规范及仓库内文档、工作流注释、评测来源引用；不修改业务实现或部署行为。

## fix: 保留MPS单音轨的HLS语言声明（2026-10-13）
- 实测 MPS 会丢失 TS 的语言标签；使用无 URI 的 muxed AUDIO group 在主列表保留源单音轨 LANGUAGE/CHANNELS。
- 核查实际 AAC 音轨数与声道，拒绝不合规产物；链接视频读取实际来源，语言标签防属性注入，未知语言不猜。
- 补齐 Compose 的 CALLBACK_SECRET 映射，与已修复的部署白名单贯通，最终回读容器实际值。

## fix: 补齐回调密钥部署并拒绝空密钥（2026-10-13）
- MPS 兜底优先读取视频流精确帧率，避免把汇总字段取整误判为降帧；持久化成功任务在重启后继续登记，无重复付费提交。
- 将 CALLBACK_SECRET 加入服务端部署白名单；轮换后回读函数与服务端实际密钥一致性。
- 实际发布遇到镜像仓库 TLS 超时与代理 502，登录及拉取最多重试三次；失败时仍停止，不跳过拉取强行重启。
- 旧转码及 YouTube 封面回调拒绝空白配置密钥，正确密钥继续处理历史任务。
- 桌面 Chrome 实际验证历史、自建、LOCAL、MPS 和 HDR10/HLG 播放；真机边界见验收记录。

## fix: 修复 MPS 兜底请求与旧通道无档位终态（2026-10-13）
- 真实故障验收发现 Video.Gop 秒字符串被 MPS 拒绝，移除覆盖并沿用专用模板设置。
- 旧通道面积 ≤854×480 没有适用档位时明确失败，避免永久转码中；自建通道低分辨率仍保留原尺寸。
- 验收分支临时 OIDC 身份、项目及 GitHub 变量已移除，工作流恢复仅使用既有生产身份。
- 云端样片、回滚、费用与真机边界见转码需求验收记录。

## fix: 补齐自建转码恢复、HDR 元数据和播放鉴权（2026-10-12）
- 提交前持久化任务，防快速回调覆盖；处理租约、manifest 身份/目录校验、attempt 产物隔离与登记恢复。
- MPS 一次兜底接入持久化轮询，失败不扫描产物；明确尺寸与音轨声道，校验输出尺寸和帧率。
- HDR10 静态 SEI 补全并复核，LOCAL libx265 静态元数据与 fMP4 对齐；动态 HDR/未知能力明确失败。
- LOCAL 跳过云 MD5，先建立全部适用档位并幂等复用，登记完成才置成功；修正分数帧率及 HLS 十进制 FRAME-RATE。
- LOCAL 登记读取验证后的实际输出属性，HEVC/fMP4 的真实 CODECS、帧率与 VIDEO-RANGE 贯通主列表。
- 私密 master/子列表和 transcode/video/init 归属校验，短期 HLS 播放授权；封面重试路径与 READY 幂等。
- 按 watchId 解析实际 videoId 后签名，缺少 client/session 时生成播放上下文，确保仅传 watchId 的各端也能使用授权地址。
- 函数并发上限、异步重试零与部署后配置核对；Actions 指定已验证镜像标签回滚；删除无引用的手动部署清单。
- CI 函数测试固定运行依赖并使用独立的托管 Python，避免 Ubuntu 系统旧 OpenSSL 包干扰；手动 CI 可完整运行 API/浏览器 E2E，PR 不取密。
- 本地后端 608 项、CLI 139 项、函数 21 项通过；完整云端与真机门槛仍以验收记录为准。
- 旧 4 个函数已备份后删除，旧专用 RAM 账号及 AK 清理完成；保留 md5、MPS 和其它业务。完整云端/真机/费用验收状态见需求目录 verification.md。

本文档记录项目的所有关键变更，按时间倒序排列。

每个 PR 合并后，在此文件顶部添加记录。

---

## feat: 自建云函数点播转码与 MPS 兜底（第一阶段实现，默认关闭）

需求与验收：`docs/requirements/2026-10-07-gpu-cloudfunction-transcode/`；设计：`docs/design/cloud-transcode.md`

- 新增 `transcode.pipeline` 开关（默认 legacy，行为零变化）：self-hosted 链路 = 自建 CPU 函数 ffprobe 探测 → 显示短边选档（≥1080 两档 / 否则单档，不放大、无 480p 新档）→ 先持久化全部档位再逐档提交 CPU remux / GPU NVENC
- 新增 FcTask 任务模型（attempt/deadline/payload 快照/原子认领）、新回调 `/transcode/cloudFunctionCallback`（attempt 校验、晚到/重复回调幂等）、超时恢复定时服务；未知 provider 不再默认成功
- 转码完成先验产物（playlist/ENDLIST/分片逐项核 OSS）再幂等登记再置状态；全失败进入 `TRANSCODE_FAILED`；主播放列表只发布成功档并输出真实 RESOLUTION/CODECS/FRAME-RATE/VIDEO-RANGE；fMP4 EXT-X-MAP init segment 登记与签名访问支持
- MPS 有限兜底：独立模板配置（保留帧率/声道/色彩）、SDR 源至多一次、HDR 源明确失败不静默转 SDR
- 新增 `functions/`：CPU（PROBE/COVER/remux）与 GPU（NVENC，SDR H.264+TS / HDR HEVC Main10+fMP4）函数源码、Dockerfile、部署清单；失败转回调且 FC 平台重试置 0，重试由应用层统一控制
- CLI 本地转码对齐：短边决策表、低清原尺寸单档、HDR 本地 libx265 Main10 不静默转 SDR、多音轨保留、probe 媒体保留字段扩展（可选兼容）
- P0 只读盘点完成：北京 FC 旧 transcode 服务 4 函数（master 匿名触发器在生产使用、代码反编译还原 720p 硬编码/无码率参数、worker 任意命令执行隐患）+ md5 函数在用保留；账户余额 6.76 元（<20 元预算上限）已列入预算控制
- 测试：后端 596 项、CLI 138 项、函数冒烟 10 项全部通过；checkstyle/ruff 0 违规
- 未完成（P3+）：云端镜像构建与函数部署、Infisical/Actions 变量贯通、GPU 配额与 NVENC HDR 实测、C01–C09 云端与真机验收、旧 FC 清理（P4）

## fix: createCover 旧快照整文档覆盖导致视频状态回退成 TRANSCODING（[PR #116](https://github.com/makewheels/video-2022/pull/116)）
- 现象：2026-09-18 上传的视频（watchId 2UGS25）转码完成且已能播放（12:35 有播放会话），约 20 分钟后刷新变成"视频尚未准备好，当前状态：TRANSCODING"；同批前两条视频正常
- 根因：`CoverLauncher.createCover` 的截帧轮询同步阻塞最长 3 分钟，结尾 `mongoTemplate.save(video)` 用进入时的旧快照整文档写回——前两条截帧 1-2 秒完成，save 早于转码回调（无副作用）；这条截帧卡满 3 分钟超时，save 晚于回调，把 READY 覆盖回 TRANSCODING
- 处理：结尾改为只对 coverId 做字段级 `updateFirst`，不再整文档覆盖；新增竞态回归测试（旧代码下红：expected READY but was CREATED）；同步更新封面业务/测试文档
- 数据修复：生产库全量扫描"status=TRANSCODING 但 transcode 已完成"的记录仅此 1 条，status 已改回 READY；页面渲染、首尾 ts 分片、封面签名 URL 复测通过
- 验证：`mvn test -pl video -Pspringboot` 569 通过、`mvn -q checkstyle:check` 通过

---

## fix: 移除观看页重复的分享按钮（[PR #115](https://github.com/makewheels/video-2022/pull/115)）
- 现象：`/watch/<watchId>` 页面出现两个分享按钮——`LikeButtons` 内的 `🔗 分享`（复制地址栏长 URL）与紧随其后的 `ShareButton`（`分享`，弹窗调 `/share/create` 生成短链）
- 根因：PR #89「feat: 视频分享链接」（2026-03-17）把 `ShareButton` 插到 `WatchPage.tsx` 里 `LikeButtons` 正下方，但未移除 `LikeButtons` 内部早先的复制按钮，两者并存至今
- 处理：删除 `LikeButtons.tsx` 的 `🔗 分享` 按钮与 `handleShare`（单文件 12 行删除），保留功能更强的 `ShareButton`（短链 + `/share/stats` 点击统计）；复制长地址用浏览器地址栏即可
- 影响面：`handleShare` 仅组件内部引用；`WatchPage.test.tsx` 用 `vi.mock` 整体替换了 `LikeButtons`；仓库无 `LikeButtons` 单测；`test/browser` E2E 无分享/clipboard 断言；Android 端 `LikeButtons.kt` 为独立实现不受影响
- 验证：`pnpm run lint` 0 error（9 个既有 warning 均在其它文件）、`pnpm exec vitest run` 13 文件 45 测试全过、`pnpm run build`（tsc + vite）通过

---

## ci: 部署链路迁到 services 机 compose + Infisical OIDC（[PR #114](https://github.com/makewheels/video-2022/pull/114)）
- 背景：生产于 2026-08-14 下线（独占机重装、`deploy.yml` 禁用、GitHub Secrets 清零），本 PR 重建生产取密与部署通道，落点改为 services 机，域名仍是 `oneclick.video`
- `deploy.yml`：改用 GitHub OIDC 从 Infisical 取密——应用配置与部署身份读 `video-2022-secrets` prod（递归），镜像仓库凭据读 `common-shared` dev `/deployment`；部署段沿用 speakup 已验证的安全模式（mktemp 0600 SSH key、NUL 分隔流注入、远端一次性 env-file、一次性 docker config 目录、trap 清理、部署前打 `previous` 回滚 tag）
- 新增 `docker-compose.yml`：后端（5022）+ 开发者门户（caddy 静态站）两个服务，接入宿主机 external 网络 `edge`，由宿主机 Caddy 反代；后端限内存 2g、堆上限约 50%
- 新增 `console.Caddyfile`：门户站点配置，`try_files` 回退 `index.html` 支持 SPA 路由
- 镜像构建改 buildx + GHA 层缓存，保留时间戳 tag 与 `latest`；Smoke check 覆盖 healthCheck、首页、门户与一个真实读库的公开接口
- 删除 `scripts/deploy.sh`（旧独占机 + nginx + `docker run --network host` 形态，改造后无引用），同步 `CONTRIBUTING.md` 与 `llms.txt`
- 服务器侧配套（不在本仓库）：Infisical prod 环境从下线前保留的生产 `.env` 恢复 24 键并分 `/`、`/db`、`/oss`、`/deployment` 四路径；MongoDB 重建 `video-2022` 库 `readWrite` 账号（8-27 全量恢复只恢复了数据没恢复账号，数据本身 50 集合 / 2,194,745 文档完好）；阿里云 DNS 两条 A 记录改指 services 机；Caddy 新增站点块并签发 Let's Encrypt 证书
- 保留既有事实：`SPRING_PROFILES_ACTIVE=dev` 不改 prod——`application-prod.properties` 会把 OSS bucket 切到 `video-2022-prod` 并启用 jks/443，而存量 1800+ 条视频记录指向 dev bucket 对象
- 验证：合并前用 ACR 现成镜像 + Infisical prod 配置实跑，容器 15 秒 `healthy`、内存 261MB；日志确认连上 `10.0.20.14:27017`；`https://oneclick.video/video/getPublicVideoList` 返回 `code:0` 与真实记录且 OSS 签名成功；`/`、`/healthCheck`、`/console/`、`/console/assets/*`、`/w?v=` 全 200；同机 speakup / secrets / easybook / site-monitor 四站点复测 200

---

## refactor: 项目文件与文档结构重组（[PR #109](https://github.com/makewheels/video-2022/pull/109)）
- 结构审计：新增 `docs/requirements/2026-08-12-project-structure-review/`（分析、实施记录）
- 历史计划文档 `docs/plans/` 整体迁入 `docs/归档/plans/`，同步 living 文档与 `.github/skills/` 的路径指引
- `ai-agent/docs/` 历史文档迁入 `archive/`；删除断线的 Anthropic SDK 文档与两个 orphan 模块，移除 `anthropic` 依赖
- eval 子系统迁入 `video_agent/evaluation/` 子包；旧 seed 归位 `evals/legacy/`；Langfuse 稳定 ID 不受影响
- `web/test-results/.last-run.json` 退出 Git 跟踪；`.gitignore` 补 `.venv/`、`test-results/`、`playwright-report/`
- 删除含硬编码 token 的一次性脚本 `web/test-chat-ui.mjs`、死配置 `.readthedocs.yaml`、遗留部署文件 `Dockerfile-video` / `deploy-video.sh`
- 新增 ai-agent CI Job（CI 由 9 个 Job 变为 10 个）
- 索引同步：README/关键设计补全 API 9-10 与业务 11-13，`llms.txt` 补 ai-agent，重写 `web/README.md` 与 `ai-agent/README.md`
- 验证：`uv run pytest`（ai-agent 178 通过）、`git diff --check`、全仓引用 grep

---

## feat: Video Agent 版本化评测与 Langfuse Experiment
- 新增一需求一目录文档规范，需求计划、验收记录和结果不再混入扁平 `docs/plans`
- 将旧 49 条 seed 迁移为 Regression，建立 15 条 Smoke 和 5 条高风险多轮 Dataset
- 新增 schema/validator、多维确定性 grader、可重置 fixture、脚本化多轮模拟器和可选 LLM Judge
- 接入腾讯云 Langfuse Dataset/Experiment，使用稳定 item ID、trial metadata 和多维 trace scores
- Kimi K3 fixture baseline：Regression 49/49、Smoke 15/15 `pass^3`、Multi-turn + Judge 4/5
- 发现多轮确认后未调用删除工具却声称成功的真实失败；安全与最终状态仍由确定性 veto 裁决
- 对 429/5xx 增加有限退避重试；401 不重试；密钥不进入仓库

---

## feat: 本地转码通道（客户端 FFmpeg 转码后回传，零云转码成本）
- 新增转码方式 `transcodeMode`：`AUTO`（默认，云端 MPS/云函数）/ `LOCAL`（客户端本机 FFmpeg 转码后回传）
- `LOCAL` 模式下 `onRawFileUploadFinish` 跳过服务端云转码与 MPS 截帧，等待客户端回传
- 新增转码 provider `LOCAL_TRANSCODE`、封面 provider `LOCAL_COVER`；登记复用现有 `TranscodeCallbackService.onTranscodeFinish`
- 新增接口：`POST /transcode/local/createTranscode`、`/transcode/local/finishTranscode`、`/cover/local/createCover`、`/cover/local/finishCover`（均需登录态）
- CLI 新增 `video upload-local`：ffprobe → 创建(LOCAL) → 上传原片 → 逐档本地 ffmpeg 切 HLS 上传 → 登记 → 本地截帧封面
- 单测覆盖本地转码两档就绪流程与零 MPS 断言、本地封面登记
- 更新转码业务/接口文档与 CLI README

## fix: 播放链路与开发者控制台收口
- Web 播放器对齐后端播放会话协议，补上 `playbackSessionId`、退出上报和 `sendBeacon` 退出
- `/file/access` 改为校验 HMAC-SHA256 签名和时间窗口，不再只透传 sign 参数
- 全局异常响应不再向客户端暴露 stack trace，详细堆栈仍保存在异常日志中
- 开发者控制台统一到当前 OAuth 应用模型，补齐 `/developer/stats` 和基于开发者 JWT 的 Webhook 管理 API
- Console 的 Stats / Webhooks / Apps 页面已接通真实后端统计与配置数据
- 补充播放签名、文件访问、开发者统计相关回归测试
- 更新播放、系统服务、测试总览和 AGENT 文档地图

---

## improve: CLI 可靠性与配置体验
- CLI 网络错误、HTTP 错误、无效 JSON 响应统一输出 JSON 错误，不再直接抛 Python traceback
- 新增 `config` 命令组：`show`、`set-base-url`、`set-token`、`clear-token`、`clear`
- `auth logout` 改为仅清除保存的 token，保留其他本地配置
- `video create` 默认类型修正为 `USER_UPLOAD`，兼容旧别名 `UPLOAD`
- `video update` 支持 `UNLISTED` 可见性
- `watch` 命令对齐当前播放会话 API：`start` 支持 `video-id`，`heartbeat` 使用 `playbackSessionId/currentTimeMs`，新增 `watch exit`
- `stats aggregate --output table` 现在支持后端真实的 ECharts 结构响应
- 更新 `AGENT.md`：补充文档地图，移除旧目录名表述，统一到当前项目结构
- CLI 单元测试更新为 118 个通过

---

## feat: 视频分享链接
- 短链接生成与重定向
- 分享统计追踪 (点击量)
- 前端: 分享按钮 + 复制链接 + 社交分享
- 移动端: 系统分享弹窗
- CLI: share create/stats 命令

---

## feat: 观看历史页面
- 观看历史分页查询 (按时间倒序)
- 清除观看历史功能
- 前端: WatchHistoryPage
- 移动端: Android/iOS 观看历史页面
- CLI: watch history/clear-history 命令

---

## feat: 站内通知系统
- 通知实体与 MongoDB 存储
- 通知类型: 评论回复、新订阅、视频点赞、评论点赞
- 通知列表分页查询
- 标记已读/全部已读
- 未读数量 API
- 前端: 通知铃铛图标 + 未读数 badge + 通知列表
- 移动端: 通知页面 (Android + iOS)
- CLI: notification list/read/read-all 命令
- Open API v1: GET /api/v1/notifications

---

## feat: Webhook JWT 管理 API
- 开发者应用注册与管理 (CRUD)
- JWT 令牌签发与验证（24小时过期）
- Webhook 配置与事件推送
- HMAC-SHA256 签名验证
- CLI 开发者工具命令
- 控制台应用管理和 Webhook 配置页面

---

## feat: API 令牌桶限流
- 令牌桶限流算法（默认 60次/分钟，10000次/天）
- 支持按应用自定义配额
- IP 级别兜底限流（未认证请求）
- 限流状态响应头：X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset
- 超限返回 429 Too Many Requests
- RateLimitRecord MongoDB 持久化限流状态
- RateLimitFilter 拦截 /api/v1/** 请求
- CLI: `developer rate-limit-status` 命令

---

## refactor: 迁移 Copilot 指令到 AGENT.md
- 将 `.github/copilot-instructions.md` 迁移到项目根目录 `AGENT.md`
- 统一 AI 助手配置文件位置

---

## fix: 镜像仓库清理与安全加固
- 部署脚本新增远程镜像仓库旧标签自动清理（仅保留最新 1 个）
- 修复文档中服务器 IP 硬编码暴露问题
- 修正 deploy.sh 环境变量模板匹配 application-prod.properties 配置
- 镜像仓库从 `b4/docker-repo` 迁移到 `b4/video-2022`
- 镜像标签简化为时间戳格式（如 `20260316-120401-0022`）

### [PR #82](https://github.com/makewheels/video-2022/pull/82) — 视频搜索
- 新增视频搜索功能，支持标题、描述、标签搜索
- MongoDB 正则匹配搜索方案
- 支持按分类筛选
- 前端搜索页面和搜索栏组件
- Android/iOS 搜索页面
- CLI search 命令

### [PR #80](https://github.com/makewheels/video-2022/pull/80) — 视频标签与分类系统
- Video 实体新增 `tags`（用户自定义标签）和 `category`（预设分类）字段
- 新增 `VideoCategory` 常量类：15 种预设分类（音乐、游戏、教育、科技等）
- 后端：VideoService、VideoRepository 支持标签/分类的增删改查与搜索
- 新增 `CategoryController` 提供分类列表接口
- API v1：UpdateVideoApiRequest 支持 tags/category 字段
- Web 前端：UploadPage、EditPage 新增分类下拉框和标签输入（chip 样式）
- Android：UploadScreen、EditScreen 新增分类选择器和标签芯片输入
- iOS：UploadScreen、EditScreen 新增分类 Picker 和标签输入
- 新增 VideoCategoryTest（5 个测试）和 VideoServiceTest 标签/分类测试（8 个测试）

### [PR #81](https://github.com/makewheels/video-2022/pull/81) — 评论列表分页
- 后端 `GET /comment/getByVideoId` 改为分页接口，支持 `page`、`pageSize`、`sortBy` 参数
- 新增 `CommentPageVO` 返回分页元数据（total、totalPages、currentPage、pageSize）
- API v1 `GET /api/v1/videos/{videoId}/comments` 同步支持分页
- Web: `CommentSection` 使用分页元数据，按钮式"加载更多"
- Android: `CommentViewModel` / `CommentRepository` 基于分页元数据加载，底部自动加载更多
- iOS: `CommentSheet` 支持分页加载，新增"加载更多"按钮
- 新增 7 个分页相关测试（元数据校验、末页、空页、超页、排序）

### [PR #79](https://github.com/makewheels/video-2022/pull/79) — Docker 镜像标签格式优化
- 镜像标签改为北京时间 + 流水线序号格式: `video-2022-20260315-175000-0042`
- 替代之前的 git commit hash 格式，更直观易读

### [PR #78](https://github.com/makewheels/video-2022/pull/78) — 功能分析与改进建议
- 新增 `docs/功能分析报告.md`：功能完成度、代码质量发现、UX 测试结果、改进建议

### [PR #77](https://github.com/makewheels/video-2022/pull/77) — 多端测试补充
- Android: 新增 5 个 ViewModel 测试 (Comment, Watch, Upload, Settings, MyVideos) — 24 个测试
- iOS: 新增 APIClientTests — 10 个测试
- Web: 新增 WatchPage, UploadPage, YouTubePage 测试 — 11 个测试
- 全平台测试: Android 101, iOS 61, Web 36

### [PR #76](https://github.com/makewheels/video-2022/pull/76) — 控制台页面实现
- Stats 页面：应用总数统计、应用列表详情
- Webhooks 页面：应用选择器、Webhook 配置表单、事件类型勾选、列表管理
- API Client 新增 webhook 管理方法
- 新增 CSS 样式（alert-warning, webhook-select, webhook-active）

### [PR #75](https://github.com/makewheels/video-2022/pull/75) — Webhook 事件派发完善
- Video 实体新增 `apiAppId` 字段，API 创建视频时自动关联 OAuthApp
- WebhookEventPublisher 完整实现：查找 apiAppId，调用 WebhookDispatchService 派发
- 集成调用：VideoReadyService、TranscodeCallbackService、VideoDeleteService
- 新增 WebhookEventPublisherTest: 11 个单元测试
- 477 个后端测试全部通过

### [PR #74](https://github.com/makewheels/video-2022/pull/74) — Docker 部署迁移
- 新增 `Dockerfile` — 多阶段构建 (Node→Maven→JRE)
- 新增 `.dockerignore` — 优化构建上下文
- 重构 `deploy.yml` — CI 构建镜像并推送阿里云容器服务，控制台单独构建部署
- 重构 `deploy.sh` — Docker pull + run 模式，自动安装 Docker
- 新增 GitHub Secrets: DOCKER_REGISTRY_USERNAME, DOCKER_REGISTRY_PASSWORD
- 更新 CONTRIBUTING.md 部署章节

### [PR #72](https://github.com/makewheels/video-2022/pull/72) — 重命名项目目录结构
- `backend/` → `server/`（后端服务）
- `frontend/` → `web/`（Web 前端）
- `developer-portal/` → `console/`（开发者控制台）
- 更新所有 CI/CD 工作流、部署脚本、Nginx 配置、React Router basename
- 更新 README.md、CONTRIBUTING.md、.gitignore、所有文档
- 467 个后端测试全部通过
### [PR #73](https://github.com/makewheels/video-2022/pull/73) — 新增 AI 友好文件和功能分析
- 新增 `llms.txt` — 遵循 llms.txt 标准，为 LLM 提供项目结构化信息
- 新增 `.github/copilot-instructions.md` — GitHub Copilot 开发指引
- 更新 CHANGELOG.md

### [PR #68](https://github.com/makewheels/video-2022/pull/68) — 添加应用版本检查功能的测试
- 后端 `AppServiceTest`: 10个集成测试（checkUpdate 7场景 + publishVersion 3场景）
- Android `UpdateViewModelTest`: 7个单元测试（版本检查、强制更新、dismiss、API错误）
- iOS `UpdateCheckManagerTests`: 12个单元测试（版本检查、强制更新、网络错误、JSON解码）
- 全部测试通过：后端451、Android 13、iOS 51
### [PR #69](https://github.com/makewheels/video-2022/pull/69) — 移除钉钉通知功能
- 删除 `etc/ding/` 包下全部 5 个类（DingService、NotificationService、RobotFactory、RobotConfig、RobotType）
- 删除 DingApi 模型类
- 清理调用方：GlobalExceptionHandler、VideoReadyService、WatchService 移除钉钉推送
- 移除 4 个 properties 文件中的 `dingtalk.*` 配置
- 移除 pom.xml 中 `alibaba-dingtalk-service-sdk` 依赖
- 移除测试中的 @MockitoBean
- 更新 10-系统服务.md 等文档
- 428 个后端测试全部通过

### [PR #68](https://github.com/makewheels/video-2022/pull/68) — 添加应用版本检查功能的测试
- 后端 AppServiceTest：10 个测试（checkUpdate 各场景、强制更新、publishVersion）
- Android UpdateViewModelTest：7 个测试（对话框显示/隐藏、API 错误、字段验证）
- iOS UpdateCheckManagerTests：12 个测试（更新检测、JSON 解码、状态管理）
- 测试结果：后端 451 ✅、Android BUILD SUCCESSFUL ✅、iOS 51 ✅

### [PR #67](https://github.com/makewheels/video-2022/pull/67) — API文档示例 + OpenAPI控制器单元测试
- 15 个 DTO 文件（56 个字段）添加 `@Schema` 注解（中文描述和示例值）
- DeveloperControllerTest：14 个测试（注册、登录、JWT 验证、应用管理）
- OAuthControllerTest：15 个测试（令牌签发、刷新、吊销、验证）
- 全部 470 个测试通过（441 + 29 新增）
### [PR #71](https://github.com/makewheels/video-2022/pull/71) — 开发流程规范文档
- 新增 `CONTRIBUTING.md` — 完整的开发流程规范
  - 开发前准备（必须先阅读文档）
  - 分支和 PR 规范
  - 多端同步修改影响矩阵
  - 单元测试要求和模式
  - OpenAPI 接口修改规范
  - 部署影响评估
  - 文档更新规范
  - 代码审查清单
- 更新 README.md 引用 CONTRIBUTING.md

### [PR #44](https://github.com/makewheels/video-2022/pull/44) — 项目重构：前后端分离
- 项目结构拆分为 `frontend/`、`backend/`、`test/` 三子项目
- 新建 React + Vite + TypeScript 前端：8 个页面、11 个组件、14 个前端测试
- 后端迁入 `backend/`，新增 `SpaController` 支持 SPA 路由
- 删除旧版 HTML/JS 前端文件和 Thymeleaf 模板
- Python E2E 测试：24 个 API 测试 + 49 个浏览器测试（替代 Java E2E + JS Playwright）
- CI 从 2 Job 扩展为 4 Job：后端测试、前端测试、API E2E、浏览器 E2E

### [PR #43](https://github.com/makewheels/video-2022/pull/43) — 文档补全与命名修正
- 新增 `docs/业务/11-视频删除与级联.md`、`12-评论与回复系统.md`、`13-视频互动.md`
- 修正测试计数：README 510→562、视频模块 105→101、播放与统计 36→39
- plan 文件名加入时分秒时间戳，修正 brainstorming skill 命名格式

### [PR #42](https://github.com/makewheels/video-2022/pull/42) — 文档补充
- 新增 `docs/api/9-评论接口.md`：评论系统 6 个接口完整文档
- 新增 `docs/api/10-点赞接口.md`：点赞系统 3 个接口完整文档
- 更新 `docs/api/2-上传视频接口.md`：补充删除、状态查询、关键词搜索、可见性字段
- 更新 `docs/测试/2-视频模块测试.md`：测试用例 82→105

### [PR #41](https://github.com/makewheels/video-2022/pull/41) — 测试覆盖补充
- 新增 23 个测试用例（450→473），覆盖评论授权、级联删除、回复链、分页排序、多用户点赞、私密视频访问控制

### [PR #40](https://github.com/makewheels/video-2022/pull/40) — 代码审查修复
- 修复 CRITICAL：`CommentService.deleteComment()` 先查询回复再删除，避免遗留 CommentLike
- 新增：`VideoDeleteService` 级联删除评论、评论点赞、视频点赞
- 更新：CI 设计文档反映合并后的单 workflow 结构

### [PR #38](https://github.com/makewheels/video-2022/pull/38) — GitHub Actions CI/CD
- 新增 `ci.yml`：集成测试自动化（PR + push to master 触发）
- 新增 `e2e.yml`：E2E 测试自动化（需配置阿里云 Secrets）
- Service Containers：MongoDB 7 + Redis 7

### [PR #39](https://github.com/makewheels/video-2022/pull/39) — CI 优化
- 合并 ci.yml 和 e2e.yml 为单个 workflow，两个 job 并行执行
- 配置 7 个阿里云 GitHub Secrets
- 集成测试无需 secrets（外部服务全部 mock）

### [PR #37](https://github.com/makewheels/video-2022/pull/37) — 分享按钮
- watch.html 添加 🔗 分享按钮（点赞按钮旁）
- 点击复制当前页面链接到剪贴板，toast 提示
- 支持 Clipboard API + fallback execCommand

### [PR #36](https://github.com/makewheels/video-2022/pull/36) — 评论系统
- 新增 `Comment` 实体 + `comment` MongoDB 集合
- 新增 `CommentLike` 实体 + `comment_like` 集合（commentId+userId 唯一索引）
- Video 实体新增 `commentCount` 字段
- 新增 `CommentService`：添加评论/回复、分页查询、删除（级联）、点赞 toggle、评论数
- 新增 `CommentController`：add、getByVideoId、getReplies、delete、like、getCount API
- watch.html 添加评论区：输入框、评论列表、回复展开、排序切换、加载更多
- 两级评论结构（顶级评论 + 回复），YouTube 风格
