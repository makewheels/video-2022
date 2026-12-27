# 接续记录

## 2026-12-27 M008 头像真实 STS/OSS 闭环（SCF 版本 22）

- 代码 PR #328（`f709c998`，版本 22，SHA256 `c84574a4…`）：`backend_runtime.py` 在 `AVATAR_ROLE_ARN` 非空时用现有 `OSS_*` 构造 `OssAvatars` 并装配三条头像旧路由；未配置时保持 404。函数环境新增非敏感键 `AVATAR_ROLE_ARN=acs:ram::1618784280874658:role/role-oss-video-2022`（共 20 键），只读预览保持开启。
- 独立测试库 `video_2022_avatarprobe` + 真实 SCF HTTP：`createAvatarFile` → `getAvatarUploadCredentials`（真实 STS，3 小时凭证）→ 客户端直传 `video-2022-dev` → `avatarUploadFinish`（绑定 `avatarFileId`，file 文档不变、旧 `avatarUrl` 保留）→ `getMyProfile` 返回 24 小时签名头像 URL 且 GET 200 字节一致；失败路径缺对象/缺文件 code 31、错用户 code 33、坏 role code 34；删除对象后完成 code 31。测试对象、测试库/用户与本地凭据已清理；恢复后 `/healthz` 200、公开列表 `code:0`、POST 与头像路由预览 403、CLS 空。
- 台账：M008 升为已交付；**110/127（86.6%），剩余 17 项**（M011、M017、M029、M074、M082–M086、M088–M090、M102、M135–M138）。

## 2026-12-27 修复 OSS 生命周期导致的 NoSuchKey 并用真实存量媒体复验

- 根因：`video-2022-dev` 生命周期规则 `817e4a12…` 含 37 天 `Expiration`，`video-2022-prod` 规则 `b9498f79…` 含 135 天 `Expiration`，两桶均未开启版本控制；历史原片/转码/封面对象已被 OSS 删除，Java 与 SCF 指向同一 dev 桶，`NoSuchKey` 不是迁移配置错误。修复前 dev 桶仅剩 936 个对象（2026-11-21/12-06/12-15 三批，均在 `videos/u_2666589900001710/`），prod 桶为空。
- 修复：从两桶生命周期规则移除 `Expiration`（保留 IA 转储与 `AbortMultipartUpload`），PUT 200、GET 回读无 `Expiration`；历史已删字节不可恢复，公开列表旧记录未擅自清理。
- 复验：用桶内仍存在的真实视频 `v_3068438100001168`（`watchId=2Y9X0N`，2 档转码、474 个 tsFile、真实封面）在独立测试库 `video_2022_realprobe` 上经真实 SCF 验证：getWatchInfo `code:0`、封面签名 200（141,395 B）、主/子清单 200、`/file/access` 302 → OSS 签名 GET 200（509,104 B），Chrome/video.js 真播放 `readyState=4, currentTime=10.74s, duration=1419.75s, error=null`；未上传任何临时 OSS 分片。探针后环境恢复 19 键一致、只读预览开启、CLS 空，测试库/用户与本地凭据已删除。
- 台账仍为 109/127（85.8%），剩余 18 项；M011/M102/M135/M137 仍未升交付，缺口为 Android 真机与切流后最终验收。详见[验收记录](deployment/tencent-scf-2026-12-26.md)。

## 2026-12-26 晚 M004 收口（SCF 函数 URL 事件适配）

- 真实函数 URL 事件实测：`queryString` 是 dict 且键全部小写（`fileId`→`fileid`），值已解码；`headers` 无 `Host`；无 `requestContext`（客户端 IP 取不到）；`headers` 含 `x-scf-remote-addr`/`x-scf-request-*`。
- PR #321（`742ae093`，版本 13）兼容 `queryString` 字符串形式；PR #322（`66693057`，版本 15，SHA256 `b8fbec47…`）在 SCF 适配器还原 19 个被网关小写的驼峰参数名、`requestContext` 缺失时用 `x-scf-remote-addr` 回填客户端地址。
- 独立测试库 `video_2022_scf_probe` 非预览探针：base64 事件体（`Invoke` `ClientContext`）`code:0`；`/file/access` 合法签名 302 + OSS HTTPS 签名 `Location`（HEAD 302 空体）、缺文件码 31、错签名码 35、缺参/POST 为遗留绑定错误；`requestLog` 记录真实客户端 IP。探针结束恢复只读预览、19 键环境一致；测试库与测试用户随后清理。
- 台账：M004 升为已交付；**109/127（85.8%），剩余 18 项**（M008、M011、M017、M029、M074、M082–M086、M088–M090、M102、M135–M138）。Java 仍在线，未切流。

## 2026-12-26 腾讯云 SCF 真实部署、只读预览与台账核销

- 云上：`video-2022-backend` 解绑并删除独占 CLS 日志主题/日志集（区域日志资源归零）；新增阿里云 DNS `serverless` CNAME → `1253319037.ap-beijing.tencentscf.com`；签发 Let's Encrypt 证书 `dRDfo8sb` 并绑定 SCF 自定义域名 `https://serverless.oneclick.video`（`$LATEST` `/*`）；`tls-cert-manager` 修复跨主域 `DNS_APEX` 并加入续期清单（RAM 策略 `v3` 增加 `domain/oneclick.video`）。
- 代码：PR #312（纯标准库 TC3 SCF 客户端、发布/回退/预览配置工具、`deploy-scf.yml`、只读预览 OSS 封面签名）、#313（Java `deploy.yml` 忽略 `docs/**`）、#314（`PublishVersion` 读取 `FunctionVersion`）、#315（预览时区遵循 `BACKEND_TIMEZONE`）均已合并。合并 #312 曾因 `docs/**` 触发 Java 部署，已在部署前取消；#313 起文档/迁移 PR 不再触发 Java 部署。
- 真实发布：`scf-package.yml` 构建 `32ee89cb`（`afd1c215…`）与 `b9bcb728`（`67da1270…`）产物；部署 → 开启只读预览 → 设 `BACKEND_TIMEZONE=UTC` → 晋级 B → 回退 A（远端 `$LATEST` SHA 回读一致）→ 重新部署 B（版本 7）→ 合并 #313–#317 后再次部署 master `5c02e465`（产物字节一致，版本 9）。每步预览冒烟通过；CLS 始终为空。
- 预览最小权限：Mongo 自定义角色 `video2022PreviewRead`（仅 `video`/`cover`/`user` 的 `find`）与用户 `video2022_preview`；URI 存入 Infisical `video-2022-secrets` prod `/preview`。预览门禁实测 healthCheck/healthz/公开列表 200，写 403、非白名单 403、遗留 Host 421；私有 OSS 封面按 7200 秒 HTTPS 签名，未签名 403、现有对象签名 200。
- 影子对照：Java 与 SCF 预览公开列表归一化后字段/排序一致；发现并修复 `createTimeString` 8 小时偏差（Java 容器 UTC vs Python 默认 Asia/Shanghai）。
- CI 身份与真实工作流：按 infra 约定创建 CAM 子用户 `video-2022`（Uin `100056944612`，仅程序访问）与最小权限策略 `video-2022-deploy`（`299456428`，仅 `video-2022-backend` 的发布动作与中转桶操作；对其他函数调用均为 `UnauthorizedOperation`），密钥写入 Infisical `video-2022-secrets` prod `/tencent-scf`；修复受限子账号初始化已存在中转桶的 409 `BucketAlreadyExists`（PR #319）。`deploy-scf.yml` 真实跑通（run `51924678834`，部署 master `2185ce76`，版本 11，冒烟全通过）。
- 台账：M001/M002/M003/M005/M006 核销为已交付（M001 在 CI 身份真实跑通后由已落地升级）；**108/127（85.0%），剩余 19 项**。证据与实测数据见[腾讯云 SCF 真实部署与验收](deployment/tencent-scf-2026-12-26.md)。

## 2026-12-18 隔离发布真实跑通（M001/M002）与 M003 回退尝试

- `deploy-serverless.yml` 真实执行成功 [run 50234936508](https://github.com/makewheels/video-2022/actions/runs/50234936508)：commit `3a00f5e2`，OSS `release-artifacts/serverless/<commit>/` 上传与回读、FC 更新、version 1、candidate/dev 别名、trigger 创建，两轮 smoke 通过；函数环境只有 `PROTOTYPE_TOKEN`/`TZ`。M001/M002 记为已落地（M001 的“前缀外拒绝写入”未单独打点）。
- 期间修复发布工具三处误判：GetFunction 不含 `instanceConcurrency`、空 VPC/NAS/OSS 挂载默认值、配置差异诊断信息。回执改为写入并上传 artifact（日志中的 receiptKey 会被 GitHub 掩码）。
- 第二次发布 [run 50237032019](https://github.com/makewheels/video-2022/actions/runs/50237032019) 成功：version 2，previousVersion 1。
- 受控回退 [run 50237378729](https://github.com/makewheels/video-2022/actions/runs/50237378729) 失败：按 receipt 把 dev 别名指回 version 1 后，smoke 报 "Remote diagnostic smoke failed"；因此 M003 不记落地。疑似版本级 `PROTOTYPE_TOKEN` 与函数级环境读取不一致，待修工具后重验。当前 dev 别名可能已指向 version 1，下次发布会自动覆盖。

## 2026-12-18 M069–M071 钱包可恢复扣款

- 用户确认新增最小幂等字段/索引后，新增[钱包交易可恢复协议](tasks/wallet-transaction-protocol.md)：PENDING 意图 → 钱包单文档原子扣款标记（`pendingCharges`）→ 幂等收尾，不假定 Mongo 副本集。
- 实现 `business/wallet_charges.py`、`ports/wallet_charges.py`、`adapters/mongo_wallet_charges.py`；每张账单关联自己的流水，修正旧实现“整批指向最后一条流水”的行为。
- 本地 Python 3.12：新增 12 项合成用例全部通过；隔离 Mongo 4 项在无 `MONGODB_URI` 的 Windows 跳过，由 CI 的 mongo:7 服务执行。全量 1137 passed / 1438 skipped（无 Mongo）/ 2 failed 均为既有 Windows 符号链接权限用例；ruff 通过。
- M072 端到端：新增 `MongoDailyBills`（每用户每期一账单、费用认领失败整单回滚）与隔离 Mongo 用例（整期样本 → 账单 → 钱包实际扣款、重放不重复、陈旧费用认领回滚）。本机 mongod 实测 18 项通过，财务相关 83 项通过。
- 未装配生产入口、未修改历史数据；真实账期样本与生产拓扑仍归 M001。台账核销为 **103/127**，剩余 24 项（1 阻塞 + 23 待做）。

## 2026-12-17 12-16 夜间批次合并与台账核销

- 拉取 master 至 `2eb497e8`，并入 [PR #291](https://github.com/makewheels/video-2022/pull/291) 飞书观看通知（iOS 单测首轮被 runner 取消，重跑后通过）。该 PR 属观看通知功能，不计入迁移台账。
- [PR #292](https://github.com/makewheels/video-2022/pull/292) 合并 `migration/night-1216` 全部 39 个提交（merge `84720e75`）：35 项新落地 + M013/M021/M022 补验；改动全部在 `serverless/`，无生产配置、云资源或真实计费/外发调用。CI 全绿。
- 台账核销：12-12 顶部 49 漏记上传域 1 项（M024–M028 实际 5/6）；12-12 后 master 合并 M019/M060/M021/M022/M013/M061 未记；M047 已于 `d947de85`（12-02）落地未记；加 #292 的 35 项，合计 **92/127 已落地**。
- 复核既有契约：M095/M097/M100/M112/M113/M118 已由现有测试覆盖（HLS init/audio、file redirects 与 302、playback exit/Beacon、comment-write 的 25 组 add 含回复、notification-read 两个入口），按 #292 同类口径核销，总账 **98/127**。
- 追加 M107：`test_cloud_task_callback.py` 已覆盖 READY 后晚回调不改状态与 old attempt 忽略，核销后 **99/127**。
- 真实验收仍为 0，M001 阻塞；剩余 28 项 = 1 阻塞 + 27 待做，除 M069 钱包协议设计外均依赖真实环境或生产切换授权。
- Windows 与 Mac 两个工作副本均无未提交改动；Mac worktree 仍停在 `40b23a97`，合并后可自行快进。

## 2026-12-12 M056 OpenAPI v1 Webhook 落地

- [PR #277](https://github.com/makewheels/video-2022/pull/277) 合并（`edac6944`）：`/api/v1/webhooks` POST/GET/DELETE + 隔离投递（签名/重试/状态），默认开关 `openapi_webhooks=False`。
- Java `ApiWebhookController` 逐条对齐：secret=32 位无连字符 UUID、status=active、DELETE 只校验应用上下文后按 id 删（跨应用/不存在都成功）。
- 本地全量 845 passed / 0 failed（基线 805），ruff 与 500 行门禁通过；真实 FC/Mongo/OAuth 验收仍归 M001，未做。
- 台账 49/127 已落地、77 待做；下一段 M060（OSS 批处理分页/时区/进度）。

## 2026-12-02 M046 两套开发者鉴权契约

- [契约、46 条方法/路径及 M047–M052 实现缺口](tasks/developer-auth-contract.md)，[四组黄金样本](../../../serverless/contracts/developer-auth/)。单数应用 JWT、开发者账号 JWT、OAuth token 分别对照旧调用。该批交付文档与合成测试数据。
- 已核对 46 个 Java 映射、4 个 JSON 共 113 个请求/响应样本。指定全量命令在本 worktree 交付前后均为 426 passed、7 failed、1369 skipped；失败涉及缺少 oss2，给定参考为 441 passed。未运行 Java MVC/Mongo 重放。

## 2026-12-02 Python 集成装配与 FC 入口

- 新增环境装配根与独立后端 FC handler。原片完成由 Mongo 收件箱受理、消费和恢复；AUTO 提交器接入 OSS、CPU/GPU 提交适配器，自建和既有云任务按各自存储处理回调与恢复；LOCAL 扫描由私有事件驱动。配置、开关与计数见 [Serverless README](../../../serverless/README.md)。
- 已用假适配器验证装配、HTTP 和定时事件。真实 MPS 查询、封面 ACL、on_ready 副作用及生产定时器待接；真实 FC 提交、云端回调、OSS 与 Mongo 副本集联调未验。

## 2026-12-01 S10.d/e 原片上传完成

- S10.d/e 已补原片完成处理、可选 HTTP 受理及隔离契约测试，生产队列和任务派发尚未装配。详见 [文件上传完成](upload/file-completion.md)。

## 2026-10-30 M033已合并，M010矩阵及兼容修复

- M033 [PR #234](https://github.com/makewheels/video-2022/pull/234)最终head `db7bfe4432db64315e6254ec0f3f4f2e8a47b933`的[CI41020464721](https://github.com/makewheels/video-2022/actions/runs/41020464721)实际12成功/2条件E2E跳过、Java787/0/0/0，Serverless API/来源/可重现构建和两种包冒烟成功。PR证据写入并回读后，15:38:53普通合并为`4ac865867a7d74847d7bc5686ae7744f57f9b783`，本地主干已快进、工作区干净。
- 15:41同基线新建`fix-m010-catalog-contract-20261030`，先写[设计](video/search-category.md)，再补真实旧MVC/完整BSON。最终实际144组（公开列表94/搜索49/分类1，123原成功/21原错误）；可见性、字面正则、Unicode/NUL、重复参数、排序分页/溢出、类型/缺失/null和只读不变性均保留。
- 生成器保留显式null及原BSON对象字段顺序；固定重放不带生成属性。Double按相同IEEE754位型比较两种canonical拼写，不混Integer/Long或负零；日期只在格式/窗口核验后归一。16:09最终生成1passed，16:12固定144组连既有公开列表/搜索一次Java15passed；新增清理保护及终版结果另记验证和本PR。
- Python四文件只修源证据：重复String参数逗号拼接、Spring BSON字符串/CSV集合/Long日期、明确null和非法空嵌套。驱动Document转字符串不同于Fastjson，保留relaxed JSON/UTF16转义；极小Double两位规则以46组真实JDK结果对照全通过，未改共享user mapper/数值格式器、依赖或业务模型。
- **本次实际**最终三个Python文件一次165passed/0skipped/1既有warning。另新进程在内存加载基线四个原文件，完整144组实际31failed/113passed，无error/skip；工作区没被还原，证明永久用例能击中修复。新Java清理入口包含AfterEach拒绝非test库，负例不接真实生产库。
- 只用独享13905及随机命名Python测试库，禁止外部媒体签名；未验M011真实封面/云网络、各端、真实FC或生产流量。固定90项现7交付、剩余83；15:41/16:09/16:12是墙钟节点，不当作主动工时或用来外推其余83项工期。

## 2026-10-30 M016已合并，M033旧云任务契约

- M016 [PR #233](https://github.com/makewheels/video-2022/pull/233)最终head `62cce22312c55fa85f663ea64b7ac6c8d430a92c`的CI41015890893实际12成功/2条件E2E跳过，Java784/0/0/0，Serverless API/来源/可重现构建及两种包冒烟成功；证据写入PR并回读后，14:56:08正常合并为`684f4e5fa194895aa010255e5af4ca4fd64f32dd`。不把设计说成运行时或云平台已验。
- 同基线新建`feat-m033-cloud-task-contract-20261030`，先写[契约设计](tasks/cloud-task-protocol.md)，只固定M033。三个真实旧Java测试产生163组：提交60、当前MVC回调69、legacy/MPS34；完整业务BSON含类型、未知字段/null/部分写入，调用时快照区分先保存后发送、PROCESSING先于登记及MPS查询租约。
- CPU/GPU客户端只连真实回环HTTP，验证UTF8/Async/固定长度及拒绝/429/5xx/中断/重定向一次POST；旧CF发送仅在Hutool边界mock，MPS为mock SDK。规划/媒体登记/READY是显式mock，不偷称M034–M038实现或完整产物验收；旧MPS后台循环截在调度边界，无遗留线程。
- 15:13三类生成实际3passed；为多键HTTP输入固定有序映射、避免JDK Map随机顺序后，仅回调重生成1passed。撤生成参数，三个新类及四类既有任务/恢复/封面回归**一次23passed/0skipped**，Checkstyle零违规，15:19结束；生成与重放是不同JVM，重叠不相加。本机无Python改动/全量重跑，最终head CI另记本PR。
- 独享Mongo8.3.7 PID47376仅监听127.0.0.1:13905，四项连接属性明确为`video_m033_d00439ce_test`；新契约先检查test库名才清理，临时脚本/数据均在系统临时目录。HTTP服务器finally关闭；未接已有27017、生产库或收费函数，没有新增运行时/业务模型/资源/配置。
- M033本机验证完成使固定台账6交付、剩余84（含1权限阻塞），不改分母、不据契约数量抬高25%粗估。14:56开分支/15:19固定重放只是墙钟节点，前置调查及后续文档/CI未逐项计时，不能外推剩余84项工期。

## 2026-10-30 下午批次合并与M016设计

- 用户要求继续至北京时间17:00，随后明确“分批merge，继续干”。此授权覆盖验证通过后的普通批次合并，不包含新增收费资源、RAM扩权、生产配置/切流或业务模型变更；旧记录中的逐批等待所有者合并不再作为本次执行限制。
- 14:24:26按#232最终head `4a1ddd309d75ee075b22fc19a29e924df5d6cc26`核验CI40999329017（12成功/2条件E2E跳过，Python1616passed、Java784passed）后正常合并为`a78813b936b6e78180feacd62a9d1632cb8b135d`；本地master干净快进，新分支`feat-m016-task-recovery-20261030`。未据此宣称合并后部署或Python切流已通过。
- M016交付[完整意图及恢复协议](tasks/task-acceptance-recovery.md)：固定真实taskId/attempt/字段、四类确认、原HTTP形状、每个deadline转换和崩溃出口；特别指出SUBMITTED先于付费调用，MPS另有独立30秒扫描，不能靠“没requestId”重发或只删除旧扫描。
- 推荐完整意图先持久受理、活跃转换前建立托管deadline护栏、条件认领与后继可恢复才ACK。产品/有限保留窗口/费用及可能收件箱字段索引明确待M017证明/另行确认；仅文档，无新运行时/资源/数据修改。已有Java2项/进程模型7项未在本次重跑，文档/台账检查和当前head CI另记本PR。
- 固定90项为5交付/1阻塞/84待做、剩余85；设计交付不把S12或M017–M023标完成，不据任务数提升粗估百分比。后续优先现有独立M033真实旧提交/回调/完整BSON契约，16:40起不再开新批次，收尾验证/普通合并/清理，不为时间点绕门禁。

## 2026-10-30 合并#231并继续M027

- 用户明确要求“merge继续做”。现场复核#231原head `73422dde`未变化、12项CI成功/2项E2E跳过，按仓库普通merge方式合并为`dec7a776b8d2678ed08b6ea02538244a26f68dd6`，本地master已干净快进。此前CI全量Python1531passed/Java783passed；不将旧head结果冒充后续master部署。
- 新建`feat-m027-local-output-20261030`，仅推进M027；先记录[内部扫描登记设计](upload/local-output-registration.md)。源码确认无独立扫描HTTP，真实AfterSave登记边界作契约，完整finish/可靠副作用仍留M028，不新增假成功入口。
- M027实现及本机验收已交付：真实Java69组完整前后BSON/调用顺序（含真实Mongo拒绝及部分插入），不带生成参数重放通过；最终Java相关8passed，Python新增85项，终版十文件一次合跑314passed/0skipped/3条既有依赖warning。Ruff/架构/500行/空白通过，完整CI与新PR结果后记。
- 终审真实Fastjson1.2.83探针抓住嵌套对象HashMap顺序及UTF16差异，仅修侧车getter；249组实际对照通过，既有69例内强化乱序/32个同哈希键/代理对后重生成重放。独立进程停用顺序修正，固定完整BSON契约1failed（预期）；正常实现的终版8/314均已另行实际跑通，不把首轮通过当补验。
- 已推送独立[PR #232](https://github.com/makewheels/video-2022/pull/232)，实现提交`e4127493f5bcd1b113e2514fcd00642f11fa66e6`；收尾只补文档链接，完整CI按最终head核验并追加PR正文，不沿用实现head或#231结果。新PR不自动合并。
- 没有生产/收费云调用、新字段/索引或切流；只对已知对象读取错误保留可选侧车warn回退，坏JSON/未知编程错误上抛。固定台账降至剩余86项，不拆新编号；M028/M019仍待做。
- 本轮10:37起现场调查，11:13只是首轮门禁；终审修正及相关Java最终重放至11:39:43，约63分钟墙钟（含依赖、构建、探针与等待），不是持续有效工时。后续文档/PR/CI等待另计，不能据单项外推90项工期。

## 2026-10-30 固定任务台账及今日三项

- 用户要求把剩余工作一次细化，不再不断追加字母层级，并授权今天先实现几项。既有remaining-work.md改为固定M001–M090：交付物、验收、实际依赖和状态；历史S阶段/PR证据不改号。
- 现场确认master `1b4eeb20`、#229/#230均已合并；master CI40846984693/既有Java部署40846984740实际success，#230 Python1429passed/1warning；API/浏览器E2E为skipped。未据此宣称真实FC上线。
- 今日范围M030订阅增删、M031通知列表/未读数、M032单条/全部已读。源码核对订阅同步写入和四个通知HTTP不依赖S12；sendNotification没有生产调用者，不凭旧清单新增通知生成/队列业务。
- 起始工作区干净，分支`feat-migration-interactions-20261030`。三项普通能力/端口/Mongo和显式HTTP均已实现，共用原身份/同步日志，三个开关默认关闭；生产入口不改。
- 真实旧MVC发现通知四路由未安装CheckToken，不能照旧清单猜成登录必需；按可选身份及null用户查询保留。User计数是Long，未新增int上限。通知缺失read为false、显式null反序列化失败，未读/批量已读只匹配BSON false，均按样本保留。
- Java `InteractionHttpContractTest,SubscriptionReadHttpContractTest,NotificationServiceTest`实际16passed/0skipped；最终86组完整HTTP/BSON（订阅32/通知读26/通知写28）生成后再次从固定文件重放，Checkstyle通过。没有真实云调用。
- Python新增102项；首轮与订阅读取/赞踩/评论/统一后端/架构共309项，307passed/2failed为两项夹具误选，修正后2项定向passed。终审又用固定Spring字节码和2组真实旧MVC样本抓住Python Unicode strip与Java trim差异，修复前2failed；抽取现有HLS的纯Java trim共用后，通知/HLS/架构最终121passed。批次重叠不相加，均0skipped、1条既有Starlette/httpx warning；不是本机全量。Ruff/500行通过。
- 单项主动工时未独立采集，不按这批共享调查/契约工作反推每项工期。当前为工作分支隔离交付、未合并，完整CI/提交以本批PR当前head为准；真实FC/各端未跑，不迁库/切流/创建云资源。下一批优先M016/M017与M027，不扩大本轮三个任务。

## 2026-10-29 S15.b.1 订阅读取隔离迁移

- 应用户17:00前再交付一个小批次的要求，从已合并#229的master `162c6d37`新建`feat-subscription-read-http`。只迁移getStatus/getMySubscriptions，共用身份/日志周期；`subscription_reads=False`默认不安装，写订阅/通知及生产入口不变。
- 真实Java2项/0skipped，26组HTTP和完整BSON黄金样本生成后再次固定文件重放。实测负skip按0、零/负limit不限条数、正limit封顶50、类型敏感匹配和重复参数；没有用PyMongo默认负limit替代旧行为。
- Python新增29项，与赞踩、统一播放/观看装配和架构共108passed/0skipped/1既有warning；Ruff/Checkstyle/500行/空白门禁通过。逐请求确认完整用户/订阅BSON不变，读取失败记录异常而非返回未订阅；真实FC/全端仍未验。
- 独立PR交付，不把上一批merge授权延伸到本批；当前head、CI及条件跳过项记录于本批PR。无迁库/切流/云资源变更，回退本批代码即可，不覆盖业务数据库。
- #229已按用户要求正常合并为`162c6d37359ed7dd2c3a76da6124b39c8cffeb9e`，master CI40843192645实际success；部署最终结果未在此确认。

## 2026-10-29 S15.a 视频赞踩隔离迁移

- 按用户要求找到本机仓库并快进拉取master至`cbc02da7`，起始工作区干净；基线CI38928696025/部署38928696127实际success，没有在途重复PR。
- 在`feat-video-reactions-http`分支实现视频like/dislike/getStatus普通用例、端口、现有Mongo适配及显式隔离装配。保留公开状态、登录先于绑定、重复参数逗号合并、ObjectId与字符串ID区别、整文档save和独立计数写入的原顺序/部分失败；默认/生产入口不变。
- 实际旧Java12项/0skipped，含56组完整HTTP/BSON黄金样本，生成后再次固定文件重放通过；Python新增62项，与评论/统一播放观看装配/架构共180passed/0skipped/1既有warning。Ruff、Checkstyle、500行和空白门禁通过；只使用系统临时目录内独立loopback Mongo。
- 实现提交`d2aea26b8f11b1cbf2c80f271c63ff7991b8d5bf`已推送[PR#229](https://github.com/makewheels/video-2022/pull/229)，[CI40841352861](https://github.com/makewheels/video-2022/actions/runs/40841352861)实际success；Linux完整Python1400passed/0skipped/1warning，来源/可重现包及其余必需检查通过，API/浏览器E2E按条件skipped。收尾文档当前head门禁继续查PR，未自行合并。
- 未调用收费服务、写生产数据、配置云资源或切流。真实FC网络/冷热性能和各端仍未跑；S15.b–e尚未迁移。
- 本阶段停点为可回退的独立PR，不继续扩大到订阅、通知、MD5或可靠任务。回退本阶段提交即可，不恢复数据库旧备份覆盖业务数据；后续按remaining-work.md依赖推进。

## 2026-10-16 收尾检查：S14评论读写已推送并合并

- 当前远端主干已包含PR #227，merge `fa83b9d823f9796cba3b899a322a7c8f61bd169a`；评论写入分支无未提交改动。CI运行38908836824所有必需项success，API/浏览器E2E按既有条件skipped。
- 本批评论添加/回复、删除与回复级联、点赞切换均有Python隔离HTTP/Mongo实现和旧Java合同对照；本机Python1338 passed、Java评论HTTP/服务28 passed。只启用显式隔离装配，未接生产入口或改生产数据。
- 总体状态和剩余清单已更新：S09.l/m已合并，S14隔离读写已交付；后续优先S15.a、S10.d/e、S11.d/e与S12.c–g。S03 OSS发布写权限和S04真实FC/Mongo网络仍是停用服务器前置验收，SpeakUp也不能仅凭代码结构迁移结果断言可无服务器运行。
- 回退点为PR #227对应merge；本次文档只记录已合并证据与下一批顺序，不改变运行配置、云资源或生产路由。

## 2026-10-16 S14.b–d 评论完整写路径

- 普通创建/回复、级联删除/计数和点赞toggle、现有Mongo/真实ObjectId及显式隔离HTTP已实现，共用既有身份/日志，写能力默认关闭。保留UTF-16长度/trim、Spring泛型JSONObject的Java容器toString、原直接错误/异常日志区分、权限短路/缺失目标和多步写残留。
- 旧MVC/独享Mongo43组完整HTTP/BSON与日志，ID由Mongo实际生成后归一比较；Python同ASGI/Mongo对照，并实测真实ID全流程、唯一索引冲突、插入/计数/级联失败与HEAD/OPTIONS/不支持方法。共用有限Double文本工具，LOCAL既有绑定同步回归。
- Python3.12.13完整1338passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java HTTP2项/既有服务26项及validate通过，临时构建/环境/独享Mongo清理。S14六条HTTP主路径具备隔离能力，真实FC/全端和扩展历史类型/并发仍未验。
- #226 headebe50904的必要CI38907386220首轮E2E产物构建因OSS SDK依赖下载Connection reset失败，定向重跑失败job后必要门禁通过，合并6963e45186dfe5c2d7b9c787088248b1cc1fe950。未绕门禁、未为网络错误修改业务，API/浏览器E2E按条件skipped。

## 2026-10-16 S11.c 补漏：缺失ID的存在性查询

- 评论写入契约调查发现旧Repository的exists(null)是Mongo查询，不是findById(null)的参数校验。修正共享LOCAL适配器的video_exists/user_exists，省略videoId沿旧code22，不提前变成通用错误；实体读取/保存仍保留原非null ID校验。
- 旧Java封面/档位HTTP新增2组实测样本，现25/30组；另测真实Mongo null键的不存在/存在，确认不把None字符串化或吞掉实际查询。Python3.12完整1288passed/0skipped/1既有warning，Ruff通过；Java HTTP共3项/validate通过，临时构建/环境/独享Mongo清理。独立修复，无生产变化；评论写入仍独立实施。
- #225必要CI38905915252通过后合并64f6c860c01bdbd9bf47f0714a505b4d8fad649c，API/浏览器E2E按条件skipped；master CI38906520040/Java部署38906519868实际success。

## 2026-10-16 S14.a.1 独立评论读取域

- 在LOCAL完成/可靠副作用依赖继续保留的同时推进独立评论域：普通分页/回复/计数、Mongo和默认关闭的显式隔离HTTP，共享身份/日志周期，不安装写操作。
- 旧MVC/独享Mongo48组完整HTTP/日志/业务只读对照，保留PRIVATE匿名与坏token可读、null/空父键、原排序/分页/整数溢出、null字段和毫秒UTC日期；先count后find，不增加用户查询或权限规则。
- Python3.12.13完整1285passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java旧HTTP1passed/0skipped、validate通过；临时环境/构建/独享Mongo清理，无实际云/生产变更。S14写入/删除/点赞/全端继续实施。
- #224必要CI38904446950成功后合并93ceeaa5819b74850894b909324bf1124fea2f6d，API/浏览器E2E按条件skipped；其master CI38905037876成功，Java部署最终另查。#223 master CI38904277908/部署38904277714实际success。

## 2026-10-16 S11.d.1 全档就绪状态

- 真实旧Java/独享Mongo45组完整前后状态文档，普通能力/Mongo窄写按所有提供方、currentProvider覆盖、空/缺失/混合引用与READY快照保护对照；只写status，保留updateTime/未知字段，不upsert或重放。
- Python3.12.13完整1234passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java旧状态契约1passed/0skipped及validate通过。临时文件和独享Mongo清理，没有实际云/完成HTTP/Webhook，未新增并发CAS/事务保证。
- S11后续仍需目录/文件/侧车、完成登记和副作用恢复；该普通状态能力不直接安装生产回调。#222 master CI38903236270/Java部署38903236485实际success；#223 head5a4a89fb必要CI38903808701通过后合并7e6a1407735866859a8b95c3aead970dfaafd1ee；API/浏览器E2E按条件skipped，新master最终状态另查。

## 2026-10-16 S11.b.1 只读产物校验

- 真实旧Java OutputValidator手工装配mock FileService，生成26组错误/对象调用顺序语料；Python普通声明类型/业务与显式OSS适配逐项对照。复用已有HLS解析，覆盖TS/fMP4/init、manifest缺项/重复/越界/大小、缺失/空/读取失败及finally关闭流；媒体对象只看元数据，不读取正文。
- Python3.12.13完整1186passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java契约1项/M3u8工具6项通过，validate通过。旧Java该语料没有HTTP/Mongo/真实云；Python完整套件Mongo独享回环。临时文件/进程清理，无生产入口/任务/索引变化。完成写入/就绪仍未装配。
- #222 headbe41daa1必要CI38902804274通过后合并2a529593d06ef0366683551629d9a9862f3be37b；API/浏览器E2E按条件skipped。#221 master CI38902487507与Java部署38902487407实际success；#222 master最后状态另查。
- 根据用户要求只读对照SpeakUp aa12443，新增[经验核对](overview/reuse-for-speakup.md)：区分请求内await并行与不等待的后台任务、永久通知循环、SSE与普通正文外壳，以及托管数据库/静态资源。仅记录已验证方法与待验事项，优先继续video-2022，不提前宣布无需服务器。

## 2026-10-16 S11.a.2 / S11.c.2 LOCAL档位创建

- 接续#221，旧Java真实HTTP/Mongo29组完整样本与Python普通能力/适配/显式隔离POST；保持两档预建、精确帧率/HDR/色彩/音轨字段、旧单精度输出尺寸、已登记媒体与档位不覆盖、READY保留和STS/部分写入失败语义。finish扫描/就绪路径未安装，不能用空实现交付。
- Python3.12.13完整1157passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java旧HTTP1passed/0skipped、validate通过。首次提供方LOCAL与LOCAL_TRANSCODE的BSON差异已修正后完整复跑。临时构建/依赖/独享Mongo清理，无云媒体调用或生产变化。
- #221 head0d390117必要CI38901850629通过后合并3f700a15ac5f2720464a98063b8c869143a48ded；API/浏览器E2E按既有条件skipped。该master CI/部署最终结果后续查证。S11继续目录/文件/清单、完成/就绪/故障与CLI侧车回归，仍非整体完成。

## 2026-10-16 S11.a.1 / S11.c.1 LOCAL封面

- 已基于#220 merge b9355e17实施旧封面24组HTTP/完整前后BSON契约、Python普通能力/Mongo/显式隔离HTTP，共用既有身份和同步日志；create/finish默认不装配，需明确对象能力与访问前缀。
- 保持AUTO视频可创建、非LOCAL提供方可完成、缺失文件仍挂接、重复创建不去重、重复完成刷新时间，以及STS/多次保存失败时的部分写入；不新增对象存在检查或READY回调。rich-video固定动态JSON null保留、媒体帧率/时长与映射字段省略。
- 本机Python3.12.13完整1123passed/0skipped/1既有warning，Ruff/架构/500行/空白通过；Java HTTP2项/既有封面1项及validate通过。临时目录/独享Mongo均清理，无生产/收费云调用。真实FC、CLI、转码档位与目录/侧车等S11剩余项继续推进，不能把封面子项当整个LOCAL完成。
- #220 headbdb8b770必要CI38899532743成功后合并b9355e17，API/浏览器E2E按条件skipped；其master CI38899968124与Java部署38899968233实际success。

## 2026-10-16 S10.b.2 状态轮询合并

- 公司分支71d862e6接续，修正旧MVC不支持方法在身份拦截前通用错误、仅异常日志的语义；head57698ba1经必要CI38899073226成功后，PR#219合并80f96969ef4c5abee688cb8cdd80039ac93da042。API/浏览器E2E按既有条件skipped，不记为通过。
- Python3.12完整1084passed/0skipped，旧Java状态HTTP2passed/0skipped及validate通过；没有真实FC/全端上传验收。Mac旧观看日志未提交改动完整保存在原分支对应stash中，没有覆盖公司代码。

## 2026-10-16 S12.b.1 进程终止模型实验

- 测试目录新增强制结束子进程的模型实验，按现有FcTask字段/写入顺序固定保存后无唤醒、认领后未发送、模拟受理后无响应、响应后未确认和完整意图先保存五个崩溃点；独立客户端回读，实际Mongo journaled写入。
- 16次并发同attempt认领只有一次修改；未发送与已受理两种业务快照无法区分，明确不能立即重发收费任务。通知仅有taskId不能恢复未保存任务，完整意图恢复仍需消费者协议。
- Python3.12.13完整1091passed/0skipped/1既有warning，Ruff通过。测试环境、数据与独享进程均系统临时目录清理。无生产新字段/索引/队列/云调用；模拟通知与提供方账本仅测试集合，未调用Java提交器，不能代替真实平台验收。
- 2026-10-16重读官方FC异步任务、SMQ队列和FC集成资料。S12.b仍需真实可靠唤醒/deadline实验，不删除既有恢复机制；详情见[tasks/process-crash-experiment.md](tasks/process-crash-experiment.md)。

## 2026-10-16 S10.c.1 上传凭证与文件完成确认

- #217 head3fbe2a1270317f5771df7e635096b7fb8e1adfd5，必要CI38865418903全部成功后合并411807c77d5a19e90f8d91c4eb1be12d3e248349；Linux实际1032passed/1warning，PR API/浏览器E2E按条件skipped。其master CI38865818560/Java部署38865818497均success。
- 本批feat-upload-file-completion显式装配凭证/文件完成HTTP，共用身份/日志；沿旧存在/所属/服务读取顺序，文件远端元数据保存READY与BSON Long，不提交MD5/转码。OSS SDK适配只取get_object响应头并finally关闭流，凭证复用已有STS能力，均合成验证未调真实云。
- 18组真实旧HTTP/Mongo固定完整响应、前后文件、请求/异常日志和远端调用数。缺失字段应用旧构造默认、显式null覆盖默认/保存时省略，分别实测；不增加deleted/fileType/状态校验。实际创建→凭证→两次完成→失败保留READY，无原片任务入口；ObjectId/空元数据/持久化失败不重试及SDK流关闭通过。
- 本地Java9passed/0skipped及Checkstyle；Python完整1054passed/2deselected/0skipped/1既有warning。最后保留旧UserHolder缺失code15分支后，文件域25项定向全部passed/3warnings（Starlette和已有oss2语法warning）；未把定向数量称为再跑全量。Ruff/架构/500行/空白通过，Linux必要CI另核实。
- S10.c客户端直传/真实STS/OSS及全端仍未验；原片完成依赖S12可靠受理/恢复，不能起后台线程后宣称完成。后续先补S10.b.2旧状态轮询，并继续MD5/AUTO/LOCAL故障契约和S12实验。无生产配置或数据变更，回退本批即可撤隔离能力。

## 2026-10-16 S10.a.2 / S10.b.1 普通创建与完整BSON

- #216必要CI38863056517成功后合并491ae1c1；master CI38863358053/Java部署38863358026最终均成功。本批分支feat-upload-create-bson-contract基于该merge。
- 已实现纯普通创建/端口/Mongo适配/HTTP及显式隔离装配，共享已有身份和日志周期；补旧shortId跨实例原子分配、本地日期/36进制布局。生产入口未切换，没有真实OSS/STS/任务提交。
- 86组真实旧MVC/隔离Mongo固定完整响应和video/file BSON；Python同一样本经真实ASGI/独享Mongo逐字段对照。覆盖内部DTO绑定/重复字段/数值边界、默认文档、原size/LOCAL语义；三处持久化失败保持原顺序和残留、不隐式重试。真实共享ID创建、并发短ID/跨日/扩宽通过。
- 本地Java18passed/0skipped（Upload8/ID10），Checkstyle通过；Python完整1030passed/2deselected/0skipped/1既有Starlette warning。两项Windows符号链接权限用例未跑，LinuxCI另核实。Ruff/架构/500行/空白通过。初版核心935passed后扩展HTTP/内部绑定矩阵，最终以上述1030为准。
- 只交付S10.a.2创建契约部分与S10.b.1普通创建；MD5/AUTO/LOCAL恢复契约、凭证/完成确认/可靠受理继续做，YouTube普通入口尚不支持。真实FC、全部Content-Type及完整客户端上传未验。回退本批提交即可，无生产配置/数据变化。

## 2026-10-16 S10.a.1 上传旧HTTP/持久化契约

- #215 head52611fea必要CI38862223082全部成功后合并3fc6cf56；该Linux实际871passed/1warning，未排除符号链接测试；PR API/浏览器E2E按条件skipped。master CI38862530891成功，Java部署38862530726尚在执行，待查最终。
- 当前分支test-serverless-upload-contract基于3fc6cf56。新增真实旧MVC/独享Mongo UploadHttpContractTest，固定创建/凭证/文件完成/原片完成四入口；新upload主题文档盘点Web/Android/CLI调用及MD5/AUTO/LOCAL任务边界，当前Python上传主体仍未迁移。
- 实际Java7passed/0skipped、Checkstyle/500行/空白通过；包含完整创建响应/文件key形状/默认状态、401先于绑定、旧负size/LOCAL大小写、凭证字段/provider与失败、文件所属权限、远端元数据与失败不写、Controller异步受理。ID/worker/OSS均合成替代，未执行真实STS/直传/MD5/去重/付费转码。首轮when重置合成OSS异常触发旧异常，改用doReturn设置下一结果后7项全部复验通过。
- 没改Python运行源码，不为纯Java契约重复其全套；最近本机Python869passed/2符号链接项未跑、Linux871passed是前阶段实际结果。没有把旧服务级UploadFlowTest（未走Controller）称作本次HTTP验收。
- S09.a–m共13/14已合并，n真实FC/全端依赖S03/S04仍未验；主线继续S10.a.2完整创建BSON/输入绑定和MD5/AUTO/LOCAL恢复样本，再S10.b普通创建/旧状态；S12.b可靠受理实验在受理写业务前完成。无生产数据/配置变更，回退本批测试/文档即可。

## 2026-10-16 S09.m.3（13/14内）正文编码

- #214 head4ceef7ee必要CI38861507062全部成功后合并8e85319d（PR API/浏览器E2E按条件skipped）；master CI38861894969/Java部署38861894988待查最终。分支feat-serverless-body-encoding基于8e85319d。
- 92组真实旧MVC/Mongo字节样本覆盖资料/心跳/会话start/exit。共用body_text保留JSON流Unicode自动检测/非Unicode Reader与String converter显式charset/默认UTF8/坏字节替换的差异；没有统一成新校验规则。原数值词法、重复字段和业务不变。
- 完整Python实际869passed/2deselected（Windows符号链接权限）/0skipped/1既有warning，focused118passed；Java3passed/0skipped（92编码+50心跳+108会话样本共250组）/Checkstyle成功，Ruff/架构/500行/空白通过。Java默认模式实际复核固定样本，原Python资料/心跳/会话回归全过。
- m.1–m.3主要隔离装配/入口/编码矩阵已实现，必要CI仍按精确提交核对。真实FC envelope/网络/各端、全部畸形字节/异常BSON等仍未验，不能称S09/生产迁移全部完成。现役bootstrap/FC入口、生产配置和数据不变，回退本批提交即可。
- 下一独立批S10.a上传全链路契约：已只读确认/video/create、/file/getUploadCredentials、/file/uploadFinish、/video/rawFileUploadFinish四个入口，后两类完成/MD5/转码调度需S12可靠受理证据。先固定旧登录/权限/状态和部分写入，不在生产重放或隐式提交付费任务；不把云权限阻塞当停止开发理由。

## 2026-10-16 S09.m.2（13/14内）OPTIONS/CORS/HEAD

- #213 head84789f47必要CI38860678902全部成功后合并ffbfe72c（PR API/浏览器E2E按条件skipped），统一隔离装配已进入master。master CI38861085178/Java部署38861085205待查最终。
- RoutingApplication使用已装配路由表处理旧OPTIONS，保留生命周期/保护路径401、Allow及CORS差异；不使用全局宽松CORS。各GET控制器接受HEAD并保留HEAD日志metadata，原bootstrap/FC入口不切换。
- Java真实MVC/独享Mongo2passed/0skipped（16组预检矩阵+HEAD/GET及client GET跨域断言）/Checkstyle成功；Python完整777passed/2deselected（Windows符号链接权限）/0skipped/1既有warning，focused31passed，Ruff/500行/空白通过。首轮测试集合访问误用Database.client属性已修正后复验，不改运行代码放宽断言。
- m.2覆盖实际OPTIONS/HEAD和路由级客户端CORS，不等于FC/代理/真实浏览器预检全验收；新增子批m.3独立处理原计划中的正文编码，S09.m保持部分状态，不改固定14项总数。下一步字节级旧Java编码矩阵，再修共用绑定；之后继续S10.a上传契约和S12.b可靠任务实验。

## 2026-10-16 S09.m.1（13/14内）统一隔离装配

- #212 head28c69cad必要CI38860197370全部成功后合并1f459a1f（PR API/浏览器E2E按条件skipped）；已合并剩余计划细化及会话HTTP。新的master CI/Java部署待查最终，不沿用旧head结果。
- 分支feat-serverless-viewing-composition基于1f459a1f。ViewingApplication纯路由选择，build_viewing_application共享既有cycle和provider，把心跳/会话/历史/进度/可选观看日志接入显式Backend工厂，原现役入口不变。不提供ip_locations时观看日志404，不隐式调用付费服务。
- 完整Python实际757passed/2deselected（Windows符号链接权限）/0skipped/1既有warning；新装配+原播放路由+架构17passed，Ruff/500行/空白通过。私密HLS/观看日志/两路心跳/进度历史/退出清理串通，恰好10条请求日志，旧心跳不记日志；实际Mongo缓存两次lookup一次合成供应商调用。12个直接根dispatch并行混合身份不残留，12会话/12日志/零异常。
- 本批无Java运行代码或契约修改，不为Python装配重复Java全套；未把已有Java覆盖冒充本次通过。新CORS/OPTIONS旧Java调查尚在独立未提交文件，留给m.2，不混入本批。
- 下一批S09.m.2入口/CORS/OPTIONS/HEAD与扩展编码矩阵；m.1通过不等于m完成。真实FC/各端n仍依赖S03/S04；不停止独立上传/任务/其他业务的后续开发。回退本批提交即可。

## 2026-10-16 S09.l（12/14）会话HTTP与后续计划细化

- 用户明确要求细化计划后直接继续，不停在汇报/等待；新增[剩余执行清单](overview/remaining-work.md)，逐域列S03–S24剩余批次/验收/依赖，S09.l/m先行，再上传契约与可靠任务，不因云权限阻塞独立开发。没有新增业务字段/规则或生产权限授权。
- #211已合并9fdb2990，必要CI38858361309成功，Linux646passed；其master CI38858661081/Java部署38858661066均success。保留原两份未跟踪本机handoff，不混入实现提交。
- 分支feat-serverless-playback-http基于9fdb2990。PlaybackApplication/分开的Spring与Fastjson绑定、方法/媒体映射前后的身份/日志顺序，108组真实旧MVC/隔离Mongo快照；不安装现役Backend/FC入口。FastjsonString转换/宽松语法与Spring严格绑定分开，不新增所有权、退出类型枚举或重试。
- Python完整实际754passed/2deselected（Windows符号链接权限）/0skipped/1既有warning；新增108组快照+2组合测试，含架构focused118passed。Java实际7passed/0skipped（既有6项+108组矩阵1项）/Checkstyle通过，默认模式复核固定快照成功；Ruff/500行/空白通过。
- 实际独立headless Chromium→回环ASGI→独享Mongo：JSON/text/plain两种Blob sendBeacon均PASS，2会话/4请求日志/0异常，时长/进度/退出类型/清晰度正确。首轮仅对预设charset的断言失败，实测Blob原媒体类型不自动带charset，纠正探测断言后完整复验成功；没有改浏览器/客户端协议。
- Web/CLI调用形态已读源码，完整VideoPlayer关闭标签、移动端/FC仍未验；所有Fastjson扩展、任意对象String键序、UTF16/32等仍保留门槛。回退本阶段提交即可。下一批S09.m.1统一隔离Backend装配，随后m.2入口/跨域/并发矩阵；S09.n依赖真实FC权限/网络，不假称S09全部完成。

## 2026-10-16 S09.k（11/14）心跳JSON/HTTP

- #210 heade9bd5b8e必要CI38857643996全部通过后合并11588a96；PR API/浏览器E2E按条件skipped。master CI38857892522成功，Java部署38857892537待查最终。
- 分支feat-serverless-heartbeat-http基于11588a96：HeartbeatApplication和独立绑定器，50组真实旧Java HTTP/Mongo黄金样本；不装配生产入口，不新增token/视频存在/进度范围规则。保留ANY方法、先心跳后进度、跳过requestLog及异常日志，不自动重放。
- Python实际完整644passed/2deselected（Windows符号链接权限）/0skipped/1既有warning，Java实际15passed/0skipped（旧14项+50组绑定矩阵1项）/Checkstyle成功；Ruff/架构/500行/空白通过。Java默认模式实际重新核对已提交样本，不仅执行导出。
- 常见日期/毫秒/RFC1123/时区、旧lenient日期、UTF-8 BOM、字符串标量/Long/Decimal/重复键/失败写入已实测对照；UTF-16/32、全部宽松日期语法、Python datetime范围外与OPTIONS/CORS仍未验，不把样本数当完整上线验收。
- 用户要求百分比，已明确沟通估算整体开发约25%、剩余约75%；这是人工工作量估算，非实测完成率/生产验收比例，不以PR数计算。
- 下一项S09.l会话JSON/HTTP与text/plain退出，再S09.m统一隔离装配；S09.n真实FC/全端验收依赖发布权限/网络。回退本阶段提交即可，生产配置/数据未改。

## 2026-10-16 S09.j（10/14）观看日志HTTP

- 本机从已删除远端的feat-serverless-playlist-http切回master并快进至3a78683e；#192早已合并，不重复处理。原本未跟踪handoff-2026-10-15-1700.md原样保留，不混入本阶段提交。
- #209已合并3a78683e，master CI38804942689和Java部署38804942749均success；S09.i完成合并，真实FC发布/网络仍阻塞，未新增收费调用或扩权。
- 分支feat-serverless-watch-log-http新增显式WatchLogApplication，绑定/身份/普通用例/同步日志组合；Controller存在错误与服务内消失的普通错误分开，保留旧顺序，不新增权限/状态规则。未接生产入口。
- Python实际全套589passed、2deselected（Windows无符号链接权限）、0skipped、1既有Starlette warning；新增10项真实ASGI/隔离Mongo用例均通过，新增架构规则另8passed，Ruff/500行/空白通过。最初全量因两项符号链接权限失败，随后按正确pytest根目录精确排除；没有修改用例或降低CI门禁。
- Java旧HTTP九项新增全文响应断言，实际9passed/0skipped，Checkstyle通过；首次从仓库根目录运行被Checkstyle配置相对路径阻塞，改用server目录复验通过，不改构建配置。PR/必要CI以实际查询为准，未验不能称已通过。
- 下一项S09.k完整心跳JSON/HTTP；S09.l会话JSON/HTTP、S09.m统一隔离装配、S09.n真实FC/各端仍待完成。回退本阶段提交即可，无生产数据/配置变更。

## 2026-10-16 S09.i（09/14）IP查询与缓存

- #208 head9db7711f必要CI38802200501全部通过后合并9b992715；#207 master CI38801971901 success，部署38801971944 success。阶段编号/唯一总表已进入master。
- 普通IpCache record/端口、MongoIpCache、CachedIpLocations和AliyunIpApi分离，保留六小时TTL存在语义/IPv6键、结果扁平/序列化null和Decimal，具体transport单次/三秒/不自动跳转。
- Java旧IP真实Mongo6+既有4共10passed/Checkstyle，完整Python581passed/0skipped/1既有warning（新增17），Ruff/500行/空白通过；实际回环HTTP重定向与真实缓存/观看日志组合已验。
- 首轮关闭TTL清扫，最终默认开启并隔离presence索引仍10项通过；TTL仅回读定义；真实付费API/生产缓存/FC未调用或未验，非标准JSON等仍门槛。不装配生产入口。下一项S09.j日志HTTP，必要CI以实际PR为准。


## 2026-10-16 可见任务编号与总表

- 用户指出PR缺少任务编号，难以判断总量；#200–#207标题已补[S09.a]–[S09.h]，后续统一阶段编号，PR数量不作为完成率。
- [任务总表](overview/status.md)增加25个大阶段的01/25–25/25序号，以及当前S09固定14个子任务：a–h已合并，i–n剩余；其他阶段进入前细拆，不编造全项目PR总数/工期。
- #207 head70967c91必要CI38801462439全通过后合并3aa07444；#206 master CI38800934198/部署38800934192均success。最近完整Python564passed/0skipped/1既有warning。
- 本次只整理已有状态/编号与计划去重，不修改业务；真实FC发布与回退仍阻塞，下一实现项S09.i（IP与缓存）。本PR必要CI以实际页面为准。


## 2026-10-16 S09.h 观看日志/计数普通能力

- #206 head324a5643必要CI38799736062全部成功后合并47949592；#205 master CI38799371528/部署38799371563均success。
- WatchLogs/普通端口/MongoWatchLogStore保留先存在检查/去重、Int64计数、两次IP/部分失败不重放，包含实际ID/status/嵌套IP Decimal128。
- 旧Java真实HTTP9passed/Checkstyle，完整Python564passed/0skipped/1既有warning；Ruff/500行/空白通过。首轮copy架构门禁失败后移除依赖并复验，未放宽门禁。
- 具体IP/缓存、观看日志HTTP、完整心跳/会话JSON/HTTP、统一隔离装配和真实FC仍待完成。当前#206 master CI38800934198/部署38800934192待查最终。


## 2026-10-16 S09.g 观看日志/计数契约

- #205 heada6e4b71a必要CI38798954535通过后合并af055481。
- #204 master CI38798471887 attempt1因Spring Boot插件解析失败未进E2E；官方POM/JAR当前HTTP200后仅重试失败任务一次，attempt2/API/浏览器E2E均success；部署38798471808 success。
- 新真实旧HTTP/Mongo6passed/Checkstyle固定请求/实际status差异、匿名/身份去重、BSON Long及两次IP调用失败部分写入。首次Integer读取假设已修正并复验。未改运行代码/Python，无生产重放；最近Python552passed。
- 后续普通watchLog/计数和IP端口，再补心跳/会话JSON/HTTP；S09/FC仍未完成。


## 2026-10-16 S09.f 进度/历史HTTP

- #204 head07356c6f必要CI38798005770全通过后合并7156a77a；#203 master CI38797545768/部署38797545777均success。
- 显式HistoryProgressApplication组合身份/业务/同步日志，4份真实旧Java全文夹具；修正夹具导出丢null后匹配。Java真实HTTP6passed/Checkstyle，完整Python552passed/0skipped/1既有warning，Ruff/500行/空白通过。
- 未装配既有Backend/ASGI/FC入口，未验真实网络；完整心跳/会话JSON/HTTP和watchLog创建/计数仍待实施，不能称S09完成。


## 2026-10-16 S09.e 观看历史

- #203 headec305081必要CI38796946930成功后合并2fcf6c7b。
- 迁移普通历史读取/清理端口、用例与Mongo适配；保留每条日志/缺视频空字段、Java分页溢出/零负limit、两小时封面及旧空viewer语义。
- Java真实HTTP5passed/Checkstyle，完整Python541passed/0skipped/1既有warning，新增12项；Ruff/500行/空白通过。仅隔离库，签名替代，无生产清理/重放。
- S09仍缺完整JSON/HTTP组合、watchLog创建/计数与真实FC/全端验收。见[观看历史](playback/watch-history.md)。


## 2026-10-16 S09.d 播放会话/时长/退出

- #202 head4eccdb52必要CI38796068733通过后合并3991797c；#201 master CI38795766121/部署38795766316均success。
- 普通PlaybackSessions/端口/Mongo适配完成本地验收：Java旧HTTP6passed/Checkstyle，完整Python529passed/0skipped/1既有warning，Ruff/500行/空白通过。
- 保留旧时长覆盖/负值/暂停旗标忽略、退出后心跳/任意退出类型、计数溢出、无会话成功；不引入新所有权或重试。仅隔离库；完整JSON/HTTP、观看历史和FC未完成。见[会话契约](playback/playback-sessions.md)。


## 2026-10-16 S09.c 心跳持久化

- #201 head54a322de必要CI38795305473成功后合并1aff6f7f；#200 master CI38794939615/部署38794939689均success。
- 普通Heartbeat/Heartbeats/MongoHeartbeatStore组合先保存心跳后更新进度，无全局身份/应用重试；Decimal128/Long/Date/指定ID替换已对照。
- 本地Java真实HTTP/BSON14passed/Checkstyle；完整Python516passed/0skipped/1既有warning；13项新增实际隔离Mongo与故障边界。未接生产入口、尚无完整心跳JSON/HTTP、会话/历史和FC验收。


## 2026-10-16 S09.b 进度读写

- #200 head a1d1e36a必要CI38794385714全部通过后合并fec341da。PR API/浏览器E2E按既有条件skip；合并master结果另查。
- 普通ProgressUpdates/ProgressStore与MongoProgressStore保持旧findOne/save、viewer优先、null省略和BSON Long。新增真实Java BSON对照，首次_class假设被实测推翻，已按全局禁用配置纠正；最终Java11passed/Checkstyle、完整Python503passed/0skipped/1既有warning，Ruff/500行/空白通过。
- 未装配生产入口，不包含心跳正文/存储、播放会话/历史或FC验收。


## 2026-10-16 S09.a 心跳/进度契约

- 新增真实MVC/隔离Mongo10项，Maven/Checkstyle通过；仅小写playing、匿名正文viewer、跨设备原client保留、负数/null及先心跳后进度失败已固定。
- Python写入和播放会话/历史尚未迁移；本分支必要CI/PR以GitHub实际结果为准。见[契约](playback/heartbeat-progress.md)。


## 2026-10-15 20:14 文档分类与本轮最终接续点

用户要求单执行者慢慢推进，已停用subagent及旧夜间worker/report定时任务，不重新启用。
[总体进度与剩余清单](overview/status.md)按25个顶层阶段列出3个基础已交付、2个云端阻塞/未验、5个部分、15个主体未迁移；不按PR数量计算百分比。
#194已合并63fb35cb；#198最新headca80d1a9必要CI38730885954成功后合并d193fd20。
#195最新head186cd0b9 CI38731433781通过后合并356d3bab；#196最新headcc4f2658 CI38731897337通过后合并d1a5d3b0；#197最新head5efc0c8a CI38732436486通过后合并78c43a3a。
#199为文档分类/入口状态校正，旧head首轮CI38731532874已成功；最终新head须重新查CI，全部必要项通过才能合并，不用旧head代替。若已合并，不重复实施，转下一小阶段。
46份主题契约归入overview/deployment/http/user/video/playback/tasks，根目录仅五入口；更新相对链接，原51份文档保留，固定SHA历史URL不改。
GPU原型镜像按变化构建已实际生效：#199首轮Worker job116410228932为59秒且三项镜像步骤skipped；测试照常。旧首轮cache导出926.1秒保留为开销，已改仅master push写cache、PR/手工只读。
最近完整Python486passed/0skipped/1既有warning；Java访问HTTP9项、持久化故障2项、真实提交HTTP12项和相关任务/封面12项通过。没有真实FC权限/网络/回退完成，不新增付费云测试。
后续先查#199及最新master CI/E2E/Java部署实际结果，再按S08文件HTTP/S09/S12独立小阶段推进；不得生产切流、迁库、改旧计费规则或扩大权限。


## 2026-10-15 文档与分支导航整理

新增[总体进度与剩余清单](overview/status.md)，按S00–S24区分交付/部分/阻塞/未开始，与已上线转码工程分开。
主题文档移动到overview/deployment/http/user/video/playback/tasks，根目录只留五个入口，修复相对链接，保留固定SHA历史证据URL。
已prune本地过期remote-tracking缓存；远端API确认删除前7个分支，删除#187/#188已覆盖遗留后5个，未动4个待合并工作分支。
#194已合并63fb35cb；#195/#196/#197需跟随新master收尾。#198按变化构建/缓存Worker原型镜像，必要CI须查最终。
本次纯文档导航调整，检查路径/链接/内容保留，不重复业务测试。

## 2026-10-15 晚间接续：S12.a 持久化故障基线

#193合并c26f48d5后master CI38725534826/Java部署38725534873均success。
#194 head798845db转码隐式重发修复、#195 head1b2717f0文件访问契约、#196 headae614b1d纯重定向均待最新必要CI，不能沿用旧head。
新增[任务持久化故障基线](tasks/task-submission-persistence.md)，真实自建回环Mongo2passed/Checkstyle。
手工装配无Spring调度，认领前CREATED可同attempt安全提交，派发后SUBMITTED重建阻止重发且Mongo原文档不变。
本阶段只是故障证据，S12可靠唤醒/零空扫及S03云权限仍未解决；无生产任务/云收费调用。
最近完整Python486passed（#196）/0skipped/1既有warning；新Java测试不重复无关Python。



## 2026-10-15 晚间接续：S08.g 纯文件重定向

#193必要CI38724627951成功后合并c26f48d5；其Java部署38725534873已success，master CI38725534826待查最终。
#194隐式重放修复合入最新master后的head798845db须新CI通过；#195文件访问旧契约head1b2717f0须查CI。
新增[纯文件重定向](playback/file-redirect.md)，只读Mongo key/短时HMAC/3小时签名端口。
完整Python486passed/0skipped/1既有warning、Ruff通过，真实回环随机Mongo；无HTTP/后台线程/计费装配。
后续S12可靠任务故障证据与file/access实际HTTP组合分独立阶段；不擅改旧计费缺口或生产切流。
Git直连fetch超时已诊断，用当前系统代理的单命令http.proxy恢复，不修改全局Git或网络配置。


## 2026-10-15 晚间接续：S08.f 文件访问旧契约

#193 head aa9902dc必要CI38724627951全通过后合并（SHA以远端查询为准）。
#192合并master CI38724271123/部署38724271097均success。
新增[file/access完整Spring契约](playback/file-access-contract.md)，真实回环隔离Mongo9passed/0skipped、Checkstyle通过。
确认旧异步线程缺请求上下文导致访问日志/费用不落库，HTTP302与JSON成功正文仍返回；只固化不修改运行规则。
转码独立修复#194 head926ffeb3：回环复现旧POST EOF重发2次，修复后12项传输及12项任务/封面回归通过；CI须查最新。
后续先纯文件重定向和读取端口，可靠计费单独按S12可恢复/单所有者边界设计，不使用FC后台线程。

## 2026-10-15 晚间接续：S08.e 统一播放装配

master已拉取公司提交；#192精确head29c921a4必要CI38709053755成功后合并6cfcf375。
#189/#190随依赖合并自动收尾，#187/#188逐文件无独有实现，已关闭并注明由#192覆盖。
新增[显式统一播放装配](playback/backend-watch-routing.md)，保留默认路由集合、生产入口和数据边界。
本地Python3.12.13完整465passed/0skipped/1既有warning、Ruff通过，真实随机隔离Mongo。
待本PR必要CI；#192合并master CI38724271097/部署38724271123须查询最终。
交接路径handoff-2026-10-15-1700尚未在远端发现；继续以代码/PR/现行计划为据。
旧夜间worker/report调度已按用户要求禁用，不恢复；当前用户重新授权会话内继续后端及转码。
S03权限/真实FC网络仍阻塞，不开放Mongo公网、不生产切流迁库。


## 2026-10-15 连续推进：S07.b

#184公开视频列表head6d179d3c及#185发布错误定位head1f8b0a97均已提交，CI须查最终。
分支feat-serverless-search-category基于#184，新增[搜索/分类](video/search-category.md)，
受影响模块focused30passed、Ruff通过、1warning；JDK21算术边界探针已实际执行。
没有整套本机重跑或真实FC验证，不把旧Java源码/算术探针当完整HTTP验收。
本轮已连续完成观看身份、共享ID/token、用户HTTP/TCP、头像/OSS/STS、公开列表、
搜索分类及发布诊断多个阶段；剩余核心为播放、上传/可靠任务、其它业务和云端门槛。

## 2026-10-15 连续推进：S07.a

#183精确head1bcb5e97必要CI38671383841通过后合并2026014e，PR E2E按条件skipped。
分支feat-serverless-public-video-list实现[公开视频列表及统一后端组合](video/public-video-implementation.md)。
完整本地361passed/2deselected（Windows符号链接权限）/1warning，Ruff通过，包含
统一后端真实TCP。Spring7.0.5数值与Mongo5.0.3分页已直接Java探针/字节码核对；
本机离线Java夹具重跑因Maven插件缓存未解析而未执行，不能说通过。
下一步仍需用户外壳CORS/编码/FC与云网络验收，S07继续搜索/频道等，不宣布完成切流。

## 2026-10-15 连续推进：S06.k

#181新head d1675608必要CI38670457268通过后合并b52e0257；#182精确head879bf22b
必要CI38670616632通过后合并4e3f4beb，PR E2E均按条件skipped，不代替master E2E。
分支feat-serverless-avatar-lifecycle补[头像生命周期及OSS/STS适配](user/avatar-lifecycle.md)，
十二条UserController/client/session路径现已具备独立应用实现；旧生产入口仍未切换。
本地完整348passed/2deselected（Windows符号链接权限）/1warning、Ruff通过。
已运行锁定Java OSS3.16.3/core4.6.2合成黄金探针；没有真实STS/对象访问或生产写入。
后续可推进S07公开视频列表，同时补用户外壳CORS/编码/FC和真实网络验收；不能标S06完成。

## 2026-10-15 连续推进：S06.j

#180必要CI38669584312通过后精确head8e856a84合并7ef5bdad。#181初head bf72100b
必要CI38669795999通过；为解决与#180的接续文档冲突，合入依赖与master后head
d1675608，必须等新head CI，不沿用旧head通过结论。
分支feat-serverless-user-http复用上述依赖完成[九条用户路径及真实TCP](user/user-http-application.md)。
完整本地328passed/2deselected（符号链接权限）/1warning；再增4份Java黄金对照后
focused19passed，Ruff通过。工厂真实装配时钟/随机源/共享ID及异常日志，仍不替换
生产fc_handler/web入口。继续头像创建/凭证/完成链路；完整FC、CORS与网络未验。

## 2026-10-15 连续推进：S06.i

client/session已提交PR#180，精确head8e856a84；本地15passed，必要CI仍需查最终。
独立分支feat-serverless-identifiers基于master1183ae20，实现[Long ID与共享token生成](user/identifiers.md)。
已运行项目锁定Hutool5.8.25/JDK21黄金探针，本地Mongo新增6项及架构8项14passed，
Ruff通过。token共享分配用原id_counters的内部键及原字段；尚未装配生产node/时区，
真实Mongo版本/拓扑/写关注和Java共存时的单写者交接仍待验，不宣称完整登录上线。

## 2026-10-15 连续推进：S06.h

用户要求连续分阶段推进，不逐阶段等待确认。#179必要CI38667775210全部通过，
PR E2E按条件skipped，精确head079031fe已合并1183ae20。基于该master实现
[client/session持久化分配](user/client-session.md)，新增7项及架构8项共15passed、Ruff通过。
无生产入口/配置变化。下一阶段是旧Long ID和多实例Snowflake token生成；已用
项目锁定Hutool5.8.25运行临时Java探针取得固定格式样本，默认节点实际由机器派生，
不误按其他版本文档宣称默认固定1:1。后续需避免FC各实例进程内序列冲突。

## 2026-10-15 日间：S06.g2 登录提交

S06.g1 PR#178精确head6a9c99da必要CI全部通过（PR两个E2E按条件skipped），已合并
4481ece9。继续分支feat-serverless-login-submit，实现[验证码提交及用户/钱包写入](user/login-submit.md)。
真实临时Mongo回归308passed/2deselected（Windows符号链接权限）/1warning、Ruff通过；
新增9项覆盖错误、生产/非生产、换token、钱包保留和部分失败状态。无生产HTTP装配。
后续先做ID/token生成器与HTTP组合验证；事务/并发恢复尚未完成，不能称完整登录。
本阶段依赖S06.g1，回退与未验边界见独立阶段文档。

## 2026-10-15 日间重新启动：S06.g1

用户明确要求分阶段继续。基于master a2f8b150，分支feat-serverless-verification-code，
完成[验证码申请能力](user/verification-code-request.md)：现有记录不刷新，新记录保持原字段；
真实隔离Mongo验证，无生产路由/短信/索引/云配置改动。新增及架构12passed、Ruff通过；
全套270passed/3skipped/2failed（Windows符号链接权限）/1warning，详见阶段文档。
下一步为验证码提交、用户/token/钱包写入和恢复能力，完成后统一装配用户入口。
S03发布权限/S04云网络仍阻塞，不沿用已结束的夜间时间授权。

额度中断、上下文压缩或更换执行环境后，先读本页，再核对 Git、PR、CI。记录必须随阶段和重要状态更新，不能只在额度用完时补写；不保存密钥、用户数据或临时下载内容。

## 当前快照（2026-10-15 07:31，S06.f2已合并，夜间验收收尾）

- S02 [#148](https://github.com/makewheels/video-2022/pull/148) 已合并，merge `42a0ebeb0a2865adf3c6e1d8791bb276d970d8e9`；最终 [CI 38549335594](https://github.com/makewheels/video-2022/actions/runs/38549335594) success，所有必要 job 通过，API/浏览器 E2E 按 PR 条件 skipped。Linux 原型 79 passed，双包两次可重现、入口与 native 冒烟通过。
- S03 工具 [#149](https://github.com/makewheels/video-2022/pull/149) 已合并，merge `2eb0065e94795073f87ca8b9bef30d9784990276`；最新 head `7fc243c4` 的 [CI 38555210822](https://github.com/makewheels/video-2022/actions/runs/38555210822) success，Linux 原型 107 passed/1 warning，全部必要 job 通过、PR 两个 E2E skipped。云端发布与回退仍未验，不能称 S03 全部完成。
- 验收文档 [PR #150](https://github.com/makewheels/video-2022/pull/150) 已合并为 `53f275b8`。S05.a [PR #151](https://github.com/makewheels/video-2022/pull/151) 最新 head `20a71229` 的 [CI 38581828673](https://github.com/makewheels/video-2022/actions/runs/38581828673) success 后合并为 `33b1a68f`；PR E2E 按既有条件 skipped。
- S05.b [PR #152](https://github.com/makewheels/video-2022/pull/152) 最新 head b479d27b 的 CI 38584373965 全部必要 job success 后合并为 `5cf8716c`，PR E2E skipped；本地 25 项离线对照回归/Ruff/500 行通过。
- S05.c [PR #153](https://github.com/makewheels/video-2022/pull/153) 最新 head `6d9cdbcb` 的 [CI 38586272991](https://github.com/makewheels/video-2022/actions/runs/38586272991) 全部必要 job success 后已合并为 `7ff9a3f1`；PR E2E skipped。首 CI 日期失败已修正，UTC 本机551/北京时间focused5通过，最终 Linux 后端也通过；具体计数/证据保留 verification。
- S05.d [PR #154](https://github.com/makewheels/video-2022/pull/154) a1fcefd1 的 CI38587849569 必要项success后合并为fc54aee1；PR E2E skipped。
- S05.e [PR #155](https://github.com/makewheels/video-2022/pull/155) 最新 head f8fe8541 的 CI38589941727 全部必要job success后合并为12092139；PR E2E skipped。登录HTTP6项/Checkstyle已过，生产判定/TTL清理/并发未验。
- S03.b [PR #156](https://github.com/makewheels/video-2022/pull/156) 01198f60 的 CI38591679417 全部必要job success后已合并8a6b5304（PR E2E skipped）。候选role/trust仅配置，未创建/代入，真实发布回退仍阻塞。
- S05.f [PR #157](https://github.com/makewheels/video-2022/pull/157) a656f79c 的 CI38594738912 全部必要job success后合并fbb8502a（PR E2E skipped）。真实生产判定配置/索引夹具3passed，未验证实际生产配置/TTL删除时机/并发。
- S06.a #158已在全部必要CI38597432860成功后合并39af8559（PR E2E skipped）；[旧用户读取能力](user/user-reads.md)：纯端口/用例/HTTP值编码，4份固定Java HTTP与Python对照已过，完整Python165passed/Mongo1skipped，Java4passed/Checkstyle/Ruff/500行/空白通过。没有Mongo用户适配器或应用业务路由，不能称用户API已在FC迁移。
- S06.b1 #159 a9933666 的CI38620516871全部必要job成功后合并`286c3e7d`（PR E2E skipped），Java3项基线已固化。
- S06.b2 #160 f5640c6a 的CI38622565458必要项全通过后合并9fa11d75（PR E2E skipped）；Mongo只读适配器176passed，未装配HTTP，未验证BSON类型/完整请求日志/生产网络仍为门槛。
- 频道测试修复#161 head748bdd06的CI38624666455必要项全通过后合并2d9cf7f0（PR E2E skipped）；#160合并master CI38624255599/部署38624255442均success。
- S06.c1 #162 head37ce40db必要CI38626919450全通过后合并f98e91e2（PR E2E skipped），头像匿名鉴权缺口已记录，未修业务。
- S06.c2 #163 headd0ed7984必要CI38628826927全通过后合并104d54a7（PR E2E skipped）。#162合并master CI38628443843/部署38628443893均success。
- S06.c3 #164 head61ff5e55必要CI38630860497全通过后合并0ca7e09c（PR E2E skipped）；#163合并master CI38630544702/部署38630544827均success。
- S06.d1 #165 headc4f77f86必要CI38633115869全通过后合并e514ff69（PR E2E skipped）；#164合并master CI38632657026/部署38632657032均success。
- S06.d2 #166 head063a0e1d必要CI38635180591全通过后合并2017e3e5（PR E2E skipped）；#165合并master CI38634877692/部署38634877557均success。
- S06.d3 #167 head4f8d788f必要CI38637312136全通过后合并175ff4eb（PR E2E skipped）；#166合并master CI38636953114/部署38636952960均success。
- S06.d4 #168 head162eb6f0，CI38639197445首次后端在Maven插件解析失败（测试未执行）；官方POM本机HTTP200后仅重试失败任务，attempt2全部必要job成功，已合并708ac2b8，PR E2E skipped。
- S06.d5 #169 headf85cae57必要CI38641932763全部通过后合并af2c068f（PR E2E skipped）；#168合并master CI38641368850及Java部署38641369038均success，先前镜像代理失败后新部署已通过。
- 当前分支`feat-serverless-profile-update`基于af2c068f，S06.e1 [资料更新用例/适配](user/profile-update.md)：Java黄金HTTP14项+Mongo更新6项/Checkstyle，完整Python247passed/0skipped/1warning、Ruff/500行/空白通过。保持UTF-16/双字段替换/显式null、仅三字段更新、ObjectId不回退/零匹配不upsert；写入仅隔离测试库，未接生产路由/日志。
- #167合并master CI38639010341 success，但Java部署38639008711因Caddy镜像代理Bad Gateway失败；仅通过Actions重试失败job一次，attempt2仍同因失败，不继续碰运气、不直接操作服务器，不断言现役生产运行状态。新master CI/部署以实际查询为准。
- 06:05报告脚本已增强六类成果/验收边界和固定提交证据链接；本机独立headless Chrome实际点击打印/详情并验桌面/手机无整页横溢、打印CSS通过。仅系统任务临时HTML/环境，未提前打开用户可见浏览器；06:05起仍须生成/打开实际报告并核验。
- #158合并后master CI38620293672失败：浏览器频道等待选择器strict mode匹配2元素，79passed/1failed；既有Java部署38620293649成功。#159合并master CI38622137273已success（实际API/浏览器E2E通过）；部署38622137369另查询。旧失败仍有确定的并存元素证据，独立修复测试竞态。

- 本机 Git 直接访问 GitHub 临时失败，使用当前系统代理 127.0.0.1:7890 的单次 git 参数已 fetch 至合并提交；没有修改全局代理/Git 配置。
- 实际读取：本机 Infisical session 现在可用；prod `/` 存在 FC_DEPLOY_AK_ID/SECRET，`/oss` 存在数据 OSS 身份；dev 没有这些部署键。部署 RAM 用户 video-2022-fc-deploy 的已有 policy 允许 FC 函数/版本/别名/触发器/并发相关 API，无 OSS 权限。只读 FC 列表没有 serverless API 函数。密钥仅在内存/受限系统临时配置，未写 Git/报告。
- S03 将由 Actions 复用现有 OIDC，独立 OSS 前缀上传/回读后把已验证 ZIP 字节交给 FC，避免扩大现有 RAM 权限。仍需验证 Actions 权限、实际发布、同包晋级/回退。生产与 Mongo 保持现状。
- 用户新授权：夜间自主接续至 2026-10-15 08:00；06:05 起在浏览器打开 HTML 汇报。macOS launchd 已注册，同一会话每 15 分钟接续，账户额度不足等待重试；报告独立每 5 分钟更新；配置在 `~/Library/Application Support/video2022-night-run-20261014/`，报告为 `~/Documents/video2022-2026-10-15-夜间进度.html`。注册/语法/限额查询/HTML生成已验，实际触发运行记录查该目录日志。
- 当前稳定检查点：本地 CPython 3.12.12 + 锁定 web/deployment 组，Ruff 通过、103 passed、真实 Mongo 1 skipped、既有 warning 1，500 行/空白门禁通过。SDK 间接依赖 pycryptodome 4.0.0 仅发布 cp315 wheel，已限制 <4 并锁定可用 3.24.1；API ZIP 仍排除此组。
- 调度实际修复：18:45 日历已触发，但独立 CLI resume 遇到现有 writer 冲突；改成共享本机服务 Unix WebSocket RPC，18:52 实测原会话 turn/start 送达，工作中 heartbeat 跳过不并行。19:00 实际 tick 正常跳过；限额/线程读回已验。
- 云端只读检查发现旧 `fc.cn-beijing` 入口返回 InvalidVersion；用官方 CLI 3.4.11 dry-run 回读目标 `fcv3.cn-beijing.aliyuncs.com` 后修正 SDK，并实际得到目标 FunctionNotFound。ListProvisionConfigs 对不存在函数也返回 FunctionNotFound，按不存在处理；创建后及各次冒烟继续确认无预留配置，不忽略 Forbidden。最新本地完整 104 passed/1 skipped/1 warning，随后发布回归 28 passed，Ruff 通过。
- 实际隔离 publish [38577826254](https://github.com/makewheels/video-2022/actions/runs/38577826254) 对 `2eb0065e` 失败：CI 来源门槛、两组 Infisical Actions OIDC 取密、Linux 构建/入口冒烟通过，云操作返回 AccessDenied。只读核对 OSS 身份 video-2022-oss-data-dev 的 Custom policy 仅允许 GetObject/ListObjects/GetObjectMeta/GetBucketInfo，无 PutObject；附加 STS AssumeRole 权限不等于对象写入权限，当前没有配置发布专用 role。FC 身份无 OSS 权限。没有扩权或更换生产身份重试。发布日志没有操作级上下文，不能仅凭错误断定具体被拒绝 API；现有身份缺少上传权限已证实。
- 发布后只读 GetFunction 返回 FunctionNotFound，隔离 FC 未创建；没有 version/alias/receipt，真实晋级与回退未执行。23:21现有读取身份实际分页列该提交前缀为0对象；不推断其他前缀或账单。拟议隔离role的只读GetRole返回EntityNotExist.Role，未创建或扩权。S03/S04 保留阻塞，下一独立阶段为 S05 契约台账。

## 夜间验收当前检查点

- #176 headfaf37bd6必要CI38653142301全通过后合并846cb3b8；PR E2E skipped。#175 master CI38652998286/部署38652998328均success，新master CI38654503711/部署38654503779须查最终。
- [夜间验收与恢复清单](overview/night-review.md)汇总已完成/未验/失败及安全恢复；S03/S04与完整S06仍未完成。最近完整本地Python297passed，不为纯文档状态更新重复测试。
- 07:30实时五小时额度93%已用、周88%已用；优先保存/验收/最终报告，不使用付费额外或重置卡。

## S06.f2 历史检查点

- #175 head36d13246必要CI38651719556全通过后合并24377e59（PR E2E skipped）；#174 master CI38651370309/部署38651370246均success。新master CI38652998286/部署38652998328待查最终。
- [隔离更新HTTP组合](user/profile-update-http.md)新增15项，完整Python297passed/0skipped/1既有warning、Ruff/500行/空白通过。旧成功/长度/绑定/401黄金响应与真实Mongo更新次数/日志实测，只有测试应用，不改现有入口、不生产写入。

## S06.e3 历史检查点

- #174 head88c28b14必要CI38649966353全通过后合并01856f2f（PR E2E skipped）；#173 master CI38649789900/部署38649789809均success。新master CI38651370309/部署38651370246待查最终。
- [未装配JSON解码](user/profile-json-decoder.md)旧Java HTTP10项/Checkstyle、完整Python282passed/0skipped/1既有warning、Ruff/500行/空白通过。保留数字词法/重复键、拒绝容器和尾随内容，成功后组合纯用例与实际隔离Mongo写；UTF-8以外/极端输入仍未验，不装配生产入口。

## S06.f1 历史检查点

- #173 head1f815d72必要CI38648327035全通过后合并55263bf9（PR E2E skipped）；#172 master CI38648114989/部署38648115203均success。新master CI38649789900/部署38649789809待查最终。
- [隔离ASGI组合](user/profile-http-composition.md)新增9项，完整Python264passed/0skipped/1既有warning，Ruff/500行/空白通过。实际Mongo用户/文件/日志，5份黄金HTTP/3种401/日志失败恢复通过；签名替代，仅测试应用，不改现有入口，不等于FC或S06完成。

## S06.d7 历史检查点

- #172 head8dcd57a1必要CI38646677594全通过后合并44adaba1（PR E2E skipped）；#171 master CI38646352161/部署38646352029均success。新master CI38648114989/部署38648115203待查最终。
- 真实旧HTTP/隔离Mongo特殊header基线Java5项、完整Python255passed/0skipped/1既有warning，Ruff/500行/空白通过。含点名日志失败但业务成功保留，$前缀名原名落库；Python固定诊断由未验改为已验证边界，无生产入口装配。

## S06.d6 历史检查点

- #171 head397c91b0必要CI38645020667全通过后合并db56fbe1（PR E2E skipped）；#170 master CI38644545566/部署38644545434均success。新master CI38646352161/部署38646352029待查最终。
- [同步Mongo日志适配](http/mongo-request-journal.md)真实Java BSON基线7项、完整Python253passed/0skipped/1既有warning，Ruff/500行/空白通过。只在随机隔离库写入；原入口不接入，特殊键/真实网络不确定写入尚未验。
- 报告06:05:08由调度实际生成并成功调用系统open；打开标记与六类状态/固定提交链接已核验。浏览器控制工具不可用，实际屏幕显示未确认；此前独立headless交互/布局QA通过不等于可见页面验收。后续刷新文件，不重复开标签。

## S06.e2 历史检查点

- #170 head5ec65e3d必要CI38643314470全通过后合并ca38fea1（PR E2E skipped）；#169合并master CI38642888158/部署38642888150均success。新master CI38644545566/部署38644545434待查最终。
- [JSON绑定基线](user/profile-json-binding.md)真实Spring/隔离Mongo8项与Checkstyle通过：整数/布尔转字符串、未知字段忽略；容器/缺失正文等绑定失败不写资料。仅测试/文档，Python解码/路由仍未实现。

## 用户约束（接续不能丢失）

- 全部现有业务、接口、用户操作及历史播放一致，不新增需求外业务字段或规则。
- 轻量 Python、无常驻保活、响应越快越好；没有批准具体毫秒阈值，不重复要求选框架/数值。
- 本轮继续现有 Mongo，TableStore 只属未来可能性；未授权迁库位置或采购固定资源。
- 外壳与业务隔离，基于阿里云但不绑定公共逻辑；将来可替换云和 PostgreSQL/Mongo 适配器。
- Git 唯一源码，发布从 Git 经 CI 单向构建/发布；允许 OSS 存产物，禁止只在 OSS/控制台存在自研源码。
- 小阶段、多 PR、持续记录接续；已授权范围内自主推进，不在每阶段重新问是否开始。

## 当前阻塞与独立工作

- 本机 Infisical session 和 Actions OIDC 已实际成功；OSS 发布写权限阻塞已证实。后续需可审阅的隔离前缀最小权限发布身份/role 配置及 Actions 验证，不能把读取身份升级为全 bucket 写身份。当前不擅自改 RAM、不反复重试同一已知无写权限身份，先推进 S05。
- 现有 Mongo 的跨云访问、最小权限和真实 FC 冷启动未验；不擅自开放公网/改防火墙/搬库。
- 本机 Docker daemon 不可用；CI 隔离 Mongo 已验证，不能因此声称生产网络可达。
- Mongo 写库/投递间隙尚未解决；S01/S02/S05 可以先推进，不绕过恢复要求。

## 接续步骤

1. #152至#176均已合并，不重复。先核对docs-serverless-night-review独立PR/head/必要CI并收尾验收记录；07:45后不新开大阶段，08:00截止。06:05起实际报告生成/打开并验可见页面；后续完整用户HTTP隔离装配或日志/签名适配，不开放半成品生产路由、不双写。
2. 当前 master CI/E2E 已通过，但首次 publish 因 OSS 写权限失败；先解决独立发布身份权限并经审阅/验证，再运行 `gh workflow run deploy-serverless.yml --ref master -f mode=publish`；锁定实际 run 的 head，等待并检查全程日志。失败按真实错误在独立 fix 分支修复，再经 PR/CI/master CI 重试；不把旧 head 通过当新提交证据。
3. publish 成功后保存非秘密 receiptKey、commit、ZIP SHA、version、同包晋级/远端回读结果。首次没有前版不能假造回退；第二次可追溯发布后用新版 receiptKey 执行 workflow rollback，实际读回 alias/version 与冒烟。
4. S03 通过后才开始 S04 FC HTTP/冷热/原生扩展/现有 Mongo 网络；不擅自开放数据库公网、改防火墙、迁库或采购固定资源。无法安全接通则记录阻塞，推进独立 S05 契约台账。
5. 所有时间判断用实际北京时间。06:05 后运行调度报告并打开浏览器；07:45 后不开始大阶段，08:00 停止并保存检查点。额度不足时先保存、push，再由定时接续重试。

## 已查依据与未确认边界

- 阿里云 Python 运行时：https://help.aliyun.com/zh/functioncompute/python3/ 。查阅时 Python 3.12 为公测、Debian 11 x86_64；具体地域与实际 FC 配置仍需核验。
- Python 代码包：https://help.aliyun.com/zh/functioncompute/deploy-a-code-package-1 ；第三方依赖：https://help.aliyun.com/zh/functioncompute/install-third-party-dependencies-for-a-function 。依赖需与目标 Linux/架构匹配，不能上传 Windows wheel。
- uv 导出：https://docs.astral.sh/uv/concepts/projects/export/ 。候选 wheel target 为 `x86_64-manylinux_2_28`。
- 本机 Docker daemon 不可用；远程查询候选 `python:3.12.12-slim-bullseye` 镜像返回 not found。因此未验证 Debian 11 容器；Linux runner 冒烟也不能替代 FC/Debian 11 实测。若需要容器，先确认真实存在且合适的镜像，不假称已通过。
- S03/S04 才核实云资源、网络/权限、真实冷/热与 Mongo 首连。隔离发布已尝试但 FC 未创建；未核实 OSS 残留或账单，不能断言零费用。manifest 是完整性记录，不是数字签名，后续发布必须从受控 CI 获得可信摘要。
- S03 工具回退点为 S02 merge `42a0ebeb`；运行时回退以受控 receipt 的前版本为准，首次没有旧版本。现役 Java 业务未替换或切流。

## 检查点规则

- 稳定小改动完成时写本地 commit；准备 PR、长操作或中断前推送可接续分支，记录提交、PR、未提交改动及下一条操作。
- 记录命令、结果/CI 链接和必要摘要，明确 passed/skipped/pending/failed/未运行；不复制巨大日志或秘密。
- 半成品留在工作分支并标注，不把未跑测试的阶段标完成。CI 等待时不无理由重跑全套或不断提交状态刷新。
- 接续先 `git status --short`、fetch、查询 PR head/CI；未提交改动先确认归属，禁止 reset/覆盖后再调查。
- 阶段收尾写“实际成果、剩余项、回退点、下一阶段”；系统临时目录不是唯一工作记录。不承诺额度恢复后平台自动执行，恢复工作以此记录为准。

## 当前执行补充（2026-10-14 23:14，S05.e）

- 当前分支 `test-serverless-login-http-contract`，基于已合并 S05.b `5cf8716c`；S05.c #153 已合并，S05.d #154 已合并为 fc54aee1，最新查询为准。不能合并未完成 CI。
- S05.e [登录 HTTP 夹具](user/login-http-fixtures.md) 6 项集成测试+Checkstyle/空白通过，测试是真实隔离 Mongo/完整管线、固定身份；生产配置/TTL清理/并发未验。
- 此历史执行补充已完成：#154/#155均合并，当前以页首S03.b快照为准。不要回到已合并 #149/#152 重复实现。

## 当前执行补充（2026-10-14 23:55，S05.f）

- 分支 `test-serverless-production-login-contract`，基于 master12092139，独立补生产判定与TTL索引HTTP夹具；真实临时Mongo/真实EnvironmentService配置绑定，3passed/Checkstyle/空白通过，临时进程/目录清理。
- S03.b #156 已合并；已取消被替代旧head e297348c 的同PR CI38591558651，避免旧run占用并阻塞新head；没有取消masterCI或部署，不沿用旧head验收。
- S05.f #157 已合并fbb8502a；此为历史补充，以页首快照为准。TTL后台删除/生产部署/并发仍待，不使用生产账号或真实验证码。

## 2026-10-15 连续推进：S08.a 播放签名

#184精确head6d179d3c必要CI38672340446通过后合并5e27f648。
#185旧head1f8b0a97必要CI38672655387通过，但master更新后合并门禁要求新检查；
已合master为d1b8323a并推送，须等新CI。#186同理更新到c034d3a5，不沿用旧head验收。
独立分支feat-serverless-playback-authorization基于master5e27f648，实现
[旧文件签名与私密播放授权](playback/playback-authorization.md)。实际直接编译当前Java服务源
取得3组黄金HMAC，新增22项及架构8项共30passed、Ruff通过。尚无播放HTTP/媒体
清单/计费迁移；下一步getWatchInfo及主/子m3u8，不能宣称已可播放。

## 2026-10-15 连续推进：S08.b 播放信息

分支feat-serverless-watch-info基于S08.a，实现[播放信息独立HTTP能力](playback/watch-info.md)。
真实隔离Mongo新增6项、连用户HTTP/架构24passed，Ruff通过；无生产入口切换。
签名/播放详情已实现不等于URL后续路径已迁移。继续HLS子清单与主清单、302/计费。

## 2026-10-15 连续推进：S08.c/d HLS 清单

#185 更新后的必需 CI 通过并合并为 06cb03e7。#186/#187/#188 在原 head 的必需 CI
通过后，因 master 更新再次同步基线并推送，必须等待新 head 的检查，未绕过保护。
[子清单](playback/hls-child.md) 提交 #189；[主清单](playback/hls-master.md) 在独立后续分支实现。
本地播放相关 64 项实际通过、Ruff 通过，包含真实临时 Mongo 与 JDK 帧率算术核对。
主/子清单业务能力尚未注册 HTTP，生产入口不变。下一阶段是 HTTP 合约、
file/access 的重定向与可靠计费写入；OSS 权限和实际 FC/Mongo 网络验收仍待解决。

## 2026-12-27 Web/CLI 真实云网络探针与兼容修复

PR #324（版本 18）补全 SCF 函数 URL 小写 query 参数映射（含 `watchId` 等与 `[]` 后缀），新增可选只读 `ENABLE_VIDEO_DETAIL`；PR #325（版本 20）兼容 Mongo 中 Java 旧 Long `{high,low,unsigned}` 文档。独立测试库 `video_2022_webprobe` + 本机 Chrome 对真实 SCF 跑通首页、观看页、HLS 主/子清单与 `/file/access` 302 签名跳转、临时测试分片真播放、两路心跳、播放会话 start/heartbeat/exit（含 sendBeacon）、观看历史与 CLI watch 命令；探针结束恢复只读预览 19 键并清理测试库/用户/OSS 分片/凭据。台账仍为 109/127、剩余 18 项；后续已修复 dev/prod 桶生命周期 `Expiration` 并用真实存量媒体复验，见上一节；Android 真机实测仍待后续。
