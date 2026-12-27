# 本次验证与未确认项目

日期：2026-10-14。状态：用户已确认开始，P1 隔离原型开发和本地验证；尚未部署 FC 原型、修改生产配置或切换业务流量。

## 腾讯云 SCF M008 头像真实 STS/OSS 闭环（2026-12-27）

- PR #328（`f709c998`，SCF 版本 22，SHA256 `c84574a4…`）新增 `AVATAR_ROLE_ARN` 环境变量装配头像 `OssAvatars` 与 `/user/createAvatarFile`、`/user/getAvatarUploadCredentials`、`/user/avatarUploadFinish` 三条旧路由；默认不配置时保持 404。
- 真实 SCF HTTP + 独立测试库 `video_2022_avatarprobe`（用户 `u_avatar_probe`）验证：创建头像文件（`fileType=AVATAR`、`key=avatar/u_avatar_probe/<fileId>`）→ 获取真实 STS AssumeRole 临时凭证（`video-2022-dev`、`oss-cn-beijing.aliyuncs.com`、`expiration` 约 3 小时）→ 用临时凭证直传 35 B 测试对象 → `avatarUploadFinish` 绑定 `avatarFileId` 且 file 文档不变、旧 `avatarUrl` 保留 → `getMyProfile` 返回 `video-2022-dev` HTTPS 签名头像 URL（`Expires` 差约 86400 秒），GET 200 且字节一致。
- 失败路径：未上传对象完成 code 31、缺失 fileId code 31、另一用户取凭证 code 33、坏 role 取凭证 code 34；删除对象后完成 code 31。测试对象（前缀 `avatar/u_avatar_probe/`）与测试库/用户已删除，本地 RSA/URI/临时脚本已清理；SCF 函数环境恢复 20 键（新增非敏感 `AVATAR_ROLE_ARN`）、只读预览开启、CLS 空，`/healthz` 200、公开列表 `code:0`、POST 与头像路由预览 403。
- 台账：M008 升为已交付；110/127（86.6%），剩余 17 项。

## 腾讯云 SCF 真实部署与只读预览（2026-12-26）

- 详见[腾讯云 SCF 真实部署与验收](deployment/tencent-scf-2026-12-26.md)：CLS 归零、自定义域名与证书、只读预览最小权限 Mongo 用户、真实发布/回退（最终版本 11 = `2185ce76` 产物 `67da1270…`，与 `b9bcb728` 产物字节一致）、预览门禁与封面签名、冷/热/并发采样、与 Java 公开列表影子对照及 `createTimeString` 时区修复。
- CI 发布身份：CAM 子用户 `video-2022` + 策略 `video-2022-deploy`（仅本函数发布与中转桶），密钥在 Infisical `video-2022-secrets` prod `/tencent-scf`；`deploy-scf.yml` 真实跑通（run `51924678834`，版本 11），权限负例（其他函数/`ListFunctions`）均为 `UnauthorizedOperation`。
- 台账核销：M001–M006 已交付（M004 于晚间以独立测试库非预览探针验收：base64 事件体、302 签名跳转、业务错误码、非 GET 方法、日志 IP 回填）；109/127，剩余 18 项。M011/M084 为部分实测（全量多域/各端仍待授权流量）。Java 仍在线，未切流。

## M036 自建 COVER 与 YouTube 封面回调（2026-12-04）

- 基线 `fe63c38a` 全量实跑为 707 通过、1373 跳过。改动后为 726 通过、1373 跳过、0 失败，保留一个既有 Starlette 警告。Ruff 全目录通过。
- 自建 COVER 验证当前 attempt、manifest 路径和身份、文件和对象缺失、ACL 写入失败后复用结果、重复及晚回调。YouTube 验证搬运字段、独立业务回调、对象检查范围、重复刷新时间和窄写。
- 待接入 M075 的自动触发、可靠搬运和清理。仓库现有香港 Java 调用业务回调时未发送 `X-Callback-Secret`，真实回调凭据转发、香港 FC、线上 OSS 与 Mongo 验收仍待联调。

## M010 列表/搜索/分类剩余矩阵（2026-10-30下午）

基线为已合并#234的`4ac86586`，先写[设计](video/search-category.md)再实现。新Java两个JUnit方法：一个真实旧MVC矩阵、一个拒绝非test库清理的负例；实际生成[144组](../../../serverless/contracts/catalog-matrix/catalog.json)（公开列表94/搜索49/分类1），123个原成功、21个原错误。生成只写系统临时目录，再原样拷入仓库并核对SHA256；正式重放不带生成属性。

- **本次实际Java**：撤生成属性后，CatalogMatrixContractTest2项、PublicVideoHttpContractTest5项及SearchServiceTest9项一次**16passed/0failures/0errors/0skipped**，Checkstyle零违规，16:16:49结束。清理guard位于覆盖入口，BeforeEach/AfterEach均先断言test库名；负例以mock证明拒绝发生在枚举集合前，不连接真实生产库。
- **本次实际Python**：新增144个参数化例加公开列表13/搜索8，三个文件一次**165passed/0skipped**，一个既有Starlette warning；Serverless Ruff全目录通过。没有重跑本机全量，其最终head完整CI以本PR为准。
- **修复有效性**：新进程从Git读取`4ac86586`四个原Python文件，只在内存替换同名模块，用同一永久144组重放，实际**31failed/113passed/0error/0skip**；工作区未被还原。另用真实JDK21产生46组Double文本（正负最小subnormal、正负零、有限极值、科学记数、NaN/Infinity），本域私有格式器全部一致，无运行时Java依赖/共享数值格式器改动。
- **比较完整性**：完整video/user/cover前后BSON逐项对照，未知字段和明确null保留；ordered读取保存原Document字段顺序，避免将其字符串化后的内容改序。不同驱动的Double canonical文本只换算同一IEEE754位型比较，Integer/Long标记和负零不混同。日期显示先核验原本地时区格式，构造器日期须处于实际请求起止才归一，不抹平业务字段。
- **只修原差异**：重复String参数逗号拼接、String的bool/Double/集合/驱动relaxed Document JSON、CSV tags/Java trim、Long日期；明确null watch保留null，坏空嵌套按原错误返回而非伪装默认对象。旧分页溢出/空值、非正limit、字面查询及状态/HTTP错误形状不加新规则。
- **未验范围/回退**：无真实FC/云网络/有效封面URL、各端或生产流量验收，M009/M011不算完成。仅私有13905/随机Python测试库，媒体签名禁止；无业务字段/集合/索引/状态、依赖、资源或生产配置变化。回退四个Python文件及测试/语料/文档，无业务库回写/在途任务改变。

本次实际选择器如下：Java从仓库`server`根运行，必须保留四项隔离覆盖；Python从`serverless`根，用锁定依赖的私有Python3.12环境，Mongo必须是自行启动的独享回环服务。

```powershell
mvn -o -B -ntp -pl video -am test `
  "-Dtest=CatalogMatrixContractTest,PublicVideoHttpContractTest,SearchServiceTest" `
  "-Dsurefire.failIfNoSpecifiedTests=false" `
  "-Dspring.mongodb.uri=mongodb://127.0.0.1:13905/video_m010_d00439ce_test" `
  "-Dspring.mongodb.host=127.0.0.1" "-Dspring.mongodb.port=13905" `
  "-Dspring.mongodb.database=video_m010_d00439ce_test"
$env:MONGODB_URI = "mongodb://127.0.0.1:13905"
python -B -m pytest -q tests\test_catalog_matrix.py tests\test_public_video_application.py tests\test_search_application.py
```

源码语料生成使用临时目录属性`contract.catalog.output.dir`，不能手改旧预期；固定重放必须撤该属性。上述16、165、46及原代码31失败是不同维度，不累加成新增JUnit数量或生产完成率。

## M033 旧云任务协议黄金契约（2026-10-30下午）

基线为已合并#233的`684f4e5f`，Windows JDK21.0.10/Mongo8.3.7；Mongo独享`127.0.0.1:13905/video_m033_d00439ce_test`，实际核验仅回环监听/正确进程和连接响应，Java明确覆盖全部`spring.mongodb.uri/host/port/database`，不接已有27017。新测试清理前核对test库名，回环HTTP随机端口finally关闭。

- **本次实际**新增3个JUnit方法，分别真实生成并固定60/69/34组，共163组唯一旧提交/当前MVC回调/legacy及MPS契约；完整前后业务BSON含Integer/Long/Double/Date/ObjectId标记、缺失/null、整保存/窄写和部分写入，记录外部及登记时数据库快照。requestLog/exceptionLog记数量，不用随机堆栈污染业务模型。
- 初次生成3passed；固定多键输入的顺序后只重生成回调1passed，不改业务。撤掉`contract.cloud-task.output.dir`，新三类连同FcTaskFlowIntegrationTest11项、FcSubmissionPersistenceTest2项、MpsFallbackRecoveryTest6项和CoverTaskSubmissionTest1项，七类**一次23passed/0failures/0errors/0skipped**，Checkstyle零违规，15:19结束。生成/固定重放是不同JVM，不将重叠用例相加。本机没有Python改动/全量重跑；最终head完整CI另记本PR。
- 真实循环HTTP证明每组最多一次POST：断响应保留SUBMITTED、302不跟随、429原attempt、快速成功不被旧requestId更新覆盖，UTF8固定长度/header匹配。当前回调身份/路径/租约/晚到/终态/manifest getter及原错误形状、登记异常PROCESSING和对象关闭均实际对照；legacy重复仍调用两次，不擅自变幂等。MPS已有job只查、名额一次、未知受理按原失败、5分钟查询租约和超时异常出口都有完整证据。
- **显式限制**：规划/具体媒体登记/READY为mock边界，旧CF网络/Hutool及MPS SDK为mock，旧MPS异步循环仅记录调度；不是M034–M038实现、真实云端计费/冷热/设备/网络或OS进程崩溃验收。无生产重放、新依赖、业务字段/集合/索引/状态、云配置或资源修改。只撤测试/合成语料/文档即可回退。

实际重放命令从仓库`server`根运行，必须保留四项隔离覆盖，不带生成属性：

```powershell
mvn -o -B -ntp -pl video -am test `
  "-Dtest=CloudTaskSubmissionContractTest,CloudTaskCallbackContractTest,LegacyCloudTaskContractTest,FcTaskFlowIntegrationTest,FcSubmissionPersistenceTest,MpsFallbackRecoveryTest,CoverTaskSubmissionTest" `
  "-Dsurefire.failIfNoSpecifiedTests=false" `
  "-Dspring.mongodb.uri=mongodb://127.0.0.1:13905/video_m033_d00439ce_test" `
  "-Dspring.mongodb.host=127.0.0.1" "-Dspring.mongodb.port=13905" `
  "-Dspring.mongodb.database=video_m033_d00439ce_test"
```

完整范围、163组文件和归一规则见[协议契约](tasks/cloud-task-protocol.md)。已有历史测试概要不冒充本次实跑，3个新增方法也不冒充163个JUnit方法或完整Python回调。

## M016 可审阅协议设计（2026-10-30下午）

只交付[源码协议设计](tasks/task-acceptance-recovery.md)及必要状态/索引文档；无运行时代码、业务模型、配置或云资源改动。核对真实Submitter/Repository/Callback/Recovery、三个任务启动器、原片入口/全局错误映射和MPS单独恢复，不把状态注释误当实际受理确认。

- 设计覆盖完整意图重建、既有身份/attempt、护栏先于每次活跃转换、登记恢复不重转码、未知付费受理、MPS已有job只查、四类确认及有限保留/死信出口。新增技术收件箱等只是待确认项，没有新增字段/集合/索引或重试规则。
- **已有覆盖**：Java提交故障2项及本机进程/并发模型7项，见tasks既有记录；**本次未重跑**，文档批次不以这些旧数字充新增测试。14:43实际检查10份变更Markdown/137个本地链接存在、围栏配对、固定90项/5交付/1阻塞/84待做且依赖无环，`git diff --check`通过；最终head CI另持久记录在本PR。
- M017真实托管受理/延迟/保留/死信/收费、M018–M023运行时/崩溃证据、FC网络、生产切流均未做；旧Java恢复和生产所有者不变。回退只撤本文档，不恢复业务数据库。

#232已于14:24:26正常合并，merge `a78813b9`；其最终head `4a1ddd30`的CI40999329017实际Python1616passed、Java784passed，12成功/2 E2E跳过。下节为上午本机证据，不能当作下午重新跑过或M016运行时已通过。

## M027 LOCAL内部扫描登记验收（2026-10-30）

#231已按用户授权合并为`dec7a776`后继续，Windows CPython3.12.12/JDK21.0.10/Mongo8.3.7。依赖确实缺少pytest后，按uv.lock恢复到系统临时目录；独享Mongo只绑定`127.0.0.1:13904`，显式覆盖Java全部`spring.mongodb.uri/host/port/database`，Python随机测试库，不接生产或已有27017。

- Java从`server`根运行`mvn -o -B -ntp -pl video -am test "-Dtest=LocalOutputRegistrationContractTest,LocalTranscodeHttpContractTest,LocalTranscodeServiceTest,OutputValidationContractTest" "-Dsurefire.failIfNoSpecifiedTests=false"`及上述独享库属性：实际**8passed/0skipped**，Checkstyle通过。新增1个契约测试内含**69组**真实`onLocalTranscodeFinish`前缀：AfterSave同步异常边界确认登记已存但不进入finish/READY/Webhook；生成后撤掉参数重放固定JSON，完整前后BSON、对象调用和ID前缀一致。重复map键异常只去随机对象地址后缀，不改业务错误。
- Python新增**85项**。首轮新能力/LOCAL/校验/架构191passed，加File/HLS/就绪123passed，两组文件不重叠。终审getter修正并增强固定语料后，上述十个文件**一次合跑314passed/0skipped/3warnings**，不称本机全量。依赖提醒为既有Starlette/httpx弃用与固定OSS SDK两处非法转义；未改依赖掩盖warning。
- 终审用真实固定Fastjson1.2.83证实`JSONObject.getString`的嵌套对象不是输入序/字典序：首个乱序探针断言失败，后续又发现UTF16代理对差异。仅在侧车getter适配内补Java HashMap桶序、扩容/树桶链及字符串代理对，不改共用DTO绑定或运行时调用Java。249组实际Java/Python对照通过；既有69例中的字符串转换样本增强为普通乱序键、32个同哈希键及代理对后重新生成，无生成参数的最终Java相关**8passed/0skipped**。独立进程只停用对象顺序修正，固定完整BSON契约实际**1failed（预期变异失败）**，证明不是只测常量或自身实现。
- 覆盖侧车Fastjson方言/整数及字符串getter、元数据清空/错位、旧无侧车、TS/fMP4 init、全前缀及重复basename、两次清单快照、CRLF/原始EXTINF怪异规则、BSON Integer/Long与小数截断、long回绕/HALF_UP/int溢出、缺时长、全历史引用顺序、重复登记和完整失败部分写入。真实Mongo validator证明文件拒绝无新增、批插入第二片拒绝保留第一片、最终Transcode拒绝保留File/分片。
- 另验1000条分页/续令牌、第二页失败非成功局部列表、媒体不缓冲/读取关闭、未知编程异常不装作缺侧车、工厂惰性和既有完成HTTP仍404。新能力止于内部登记；M028完整回调及M019可靠副作用未交付，没有新增字段/集合/索引/状态/重试。
- 初次SDK测试14passed/3failed，原因是测试构造`OssError`漏details参数，另Ruff发现一处超长行；修正夹具/换行后纳入上述完整定向批次通过，没有改业务绕过失败。原有源代码未改Java运行时，新测试始终mock所有外部服务。
- 全serverless Ruff、架构、仓库500行门禁、`git diff --check`通过；固定90项编号唯一、4交付/1阻塞/85待做与汇总一致、依赖存在且无环，12份修改文档的137个本地链接存在、代码围栏配对。当前head完整CI在PR收尾核实。真实OSS/FC/网络/冷热/设备、生产部署切流均未跑；本机通过不作为这些验收的替身。

细节与回退见[LOCAL产物扫描登记](upload/local-output-registration.md)。本批新增PR不随“合并#231”自动合并；回退代码即可，不覆盖业务数据库。

## M030–M032 订阅与通知隔离验收（2026-10-30）

基线`1b4eeb20`，Windows CPython3.12.12/JDK21.0.10；临时目录独享Mongo8.3.7，仅绑定`127.0.0.1:13903`，Java专用隔离库与Python随机测试库不接生产。环境/缓存/查询脚本位于系统临时目录，无云调用、迁库或生产配置变更。

- Java：从`server`根运行`mvn -o -B -ntp -pl video -Pspringboot "-Dtest=InteractionHttpContractTest,SubscriptionReadHttpContractTest,NotificationServiceTest" test`，同时显式覆盖`spring.mongodb.uri/host/port/database`为独享测试库。实际**16passed/0skipped**，Checkstyle通过。新HTTP类4项最终生成86组完整HTTP/前后BSON：订阅32、通知读26、通知写28；生成参数撤掉后重新全文重放通过。首次从home以`-f`运行因multiModuleProjectDirectory错误止于Checkstyle，改正确工作目录，未绕门禁。
- Python：新增**102项**。新订阅/通知与既有订阅读取、赞踩、评论读写、统一播放/观看和架构共309项首轮307passed/2failed；两项夹具误选修正后定向2passed。终审核对固定Spring `StringToBooleanConverter`字节码，新增Java控制字符与NBSP两组真实MVC黄金样本，修复前实际2failed，证实不能用Python Unicode strip代替Java trim。抽取现有HLS纯trim原样共用后，`test_notifications.py test_hls_master.py test_hls_child.py test_boundaries.py`最终**121passed/0skipped/1既有Starlette/httpx warning**。批次有重叠不相加，不称本机全量。
- 实测纠正而非改旧业务：通知四路由原来没有CheckToken，缺失/坏token仍按null身份查询/窄写；显式null primitive read映射走旧错误而非false；频道Long计数不限制为int。成功、异常/部分写入、所有者、类型敏感ID、非正分页、HEAD/OPTIONS、坏JSON和不解析markAll正文均有旧样本。
- 另验真实唯一索引竞争、计数失败只执行一次且保留前序写入、已读回环/重复标记、find先于count、未知字段保持及三个能力默认关闭时404且无数据库访问。架构门禁纳入新HTTP外壳，不引入框架/SDK到业务层。
- Ruff及500行门禁通过；固定任务台账90个编号唯一、依赖存在且无环，状态与汇总及本地链接一致。测试依赖缺失后按锁文件恢复；首次下载证书失败，经代理和系统证书成功，未关闭TLS校验。
- 完整CI结果以本批PR当前head为准，工作分支未合并；API/浏览器E2E、真实FC/网络/冷热和Web/移动端实机没有用本机测试冒充。回退本PR全部代码改动（含兼容修正），不恢复旧数据库覆盖业务数据。

业务细节及开关见[user/subscription-notifications.md](user/subscription-notifications.md)。剩余真实验收归M040，任务分母固定90项，完成这三项不等于整个项目完成3/90。

## S15.a 视频赞踩本机验收（2026-10-29）

基线`cbc02da7`，Windows CPython3.12.12/JDK21.0.10，独立临时Mongo8.3.7、loopback端口57029；未连接生产数据库或真实云服务。

- `VideoLikeHttpContractTest,VideoLikeServiceTest`：12passed/0skipped，真实Spring MVC生成56组完整响应/前后BSON；再次不带生成参数重放，与固定JSON全文对照通过。Checkstyle为0违规。
- `test_video_reactions.py`新增62项；连同`test_boundaries.py`、`test_backend_watch_routing.py`、`test_backend_viewing_routing.py`、`test_comment_reads.py`、`test_comment_writes.py`，实际180passed/0skipped；既有Starlette/httpx弃用提醒1条。不是本机完整Python套件。
- 实际覆盖六种toggle、独立用户、公开/带身份状态、旧权限/错误顺序、重复参数、HEAD/OPTIONS、ID与字段替换、null/非法计数以及真实重复键/计数失败后的部分写入。新能力只在`video_reactions=True`装配，真正默认工厂404且无数据库访问已验。
- Ruff、500行门禁、`git diff --check`通过。首次环境缺少项目包，恢复锁定依赖；下载证书失败后按本机约定使用代理和系统证书成功，不关闭TLS验证。
- 实现提交`d2aea26b`的[CI40841352861](https://github.com/makewheels/video-2022/actions/runs/40841352861)实际success：Linux完整Python1400passed/0skipped/1warning；Linux来源/可重现包、后端/前端/CLI/AI Agent/Android/iOS及质量门禁通过，API/浏览器E2E按既有条件skipped。收尾文档当前head门禁另行记录在[PR#229](https://github.com/makewheels/video-2022/pull/229)；真实FC/网络/冷热、Web与移动端实机、生产切流均未跑。

契约及回退边界见[user/video-reactions.md](user/video-reactions.md)。回退代码提交，不恢复旧数据库备份覆盖业务数据。

## P1 本地原型进展

- 新增 `serverless/`，共用同一应用的内置 Python Handler 和 FastAPI Web 入口。仅健康检查及受鉴权保护的空请求/Mongo 单条只读诊断，不包含生产业务接口替代实现。
- Windows Python 3.12.12 实际运行 16 项测试通过，1 项真实 Mongo 查询因无配置 skipped；Ruff、500 行门禁及锁定依赖解析通过。测试覆盖请求 Base64/大小写头、文本 m3u8/302/binary 响应、诊断鉴权和错误脱敏、Mongo 连接池复用及真实本地 HTTP 统计。测试夹具不等于生产 Mongo 查询已通。
- S01 分层前的原型，两个入口各 20 个新解释器样本：Handler 模块加载 P50 30.793ms / P95 32.212ms，FastAPI P50 642.513ms / P95 781.559ms。**仅本机模块初始化，不含 FC 调度、网络、Mongo 认证或 API 业务，不能当成 FC 响应指标。** 因此优先验证内置 Handler，保留相同应用用于后续云端比较。
- 通过代理实际读取现有 `/video/getPublicVideoList?skip=0&limit=1`；只保留字段名称/类型/空值形状到 `serverless/contracts/`。它不是完整业务契约，不保存用户内容、ID 或带签名 URL。
- 本机 Docker daemon 不可用，未启动/修改 Docker；[原型 CI 38510090583](https://github.com/makewheels/video-2022/actions/runs/38510090583) 已实际 success，其中 Linux + 隔离 Mongo 17 passed；API/浏览器 E2E skipped，不等于生产网络或完整迁移验证。
- Infisical CLI 本机 session 过期，自动登录失败；先前已请求恢复。它不证明 Actions OIDC 失效，后续发布优先核验并复用 CI 取密身份，不重复索取密码或因本机单点停止独立工作。FC/生产 Mongo 仍未验证。
- 本地 FastAPI TestClient 对 httpx 给出弃用提醒；测试通过，尚未将其当作云端运行时结论。

## S01 原型分层验收（2026-10-14）

用户给定本轮截止为 **2026-10-14 17:00（Asia/Shanghai）**；目标只完成现有原型分层、验证和单独 PR，不扩到 S02/S03 或生产接口迁移。

- 实现 `business/ports/application/http/adapters/bootstrap` 边界；保留 `fc_handler.handler`、`web:app` 两个入口。配置读取集中装配层，业务无环境变量/SDK 依赖；FC envelope 从通用 HTTP 值移出。
- 同步用例被 FC 直接调用、ASGI 在线程池调用；进程应用和惰性 Mongo 池均通过锁防止首次并发重复创建。未加预热/保活，不改池大小和超时。
- 本地 Windows Python 3.12.12、锁定原依赖：Ruff 最终 0 错误；wheel 构建并重装到隔离环境通过，用 `-I` 确认从安装目录加载两个稳定入口；native 健康检查未加载 PyMongo/FastAPI。
- **实际在安装后的 wheel 上跑完整测试：43 passed，真实 Mongo 集成 1 skipped，已有 TestClient 弃用提醒 1 条**。临时环境、缓存和 wheel 均放系统任务临时目录并清理。没有连接生产 Mongo，不能把 skipped 算作通过。
- 验证覆盖：普通 Python 替代探测适配器/时钟；依赖规则及禁止依赖的反例（含相对导入）；健康/空请求无驱动；两个外壳的鉴权顺序、成功/403/404/405/503、错误脱敏、POST 正文/查询、m3u8/302/二进制；32 个并发调用的唯一序号、应用只创建一次和连接池复用。
- 上述并发是代码级并发检查，不代表 FC 并发配置、真实吞吐或冷启动已验。真实 Mongo 由 CI 隔离 Mongo 检查；PR 最终结果在对应 PR 描述追加，以 `feat-serverless-portable-layers` 查询，API/浏览器 E2E 跳过必须单列。
- 官方 HTTP 文档说明内置运行时的重复 header/query 值以逗号合并；现有原型 Request 是字符串字典，ASGI 仍沿用原型的字典转换。这轮不扩大生产协议兼容声明，S05 必须按真实业务补多值参数/头契约，再决定适配。

验收边界：这证明现有原型的用例与外壳可替换，不证明其他云/PG 已实现、生产业务已等价或部署链路已建。S02/S03、云端性能/现有 Mongo 网络及生产切流均未执行。可通过回退本轮提交恢复原型结构，无业务数据/资源回退。

## 已实际执行

- 拉取 master 至业务基线 `8e4283e5`；随后独立目录命名 PR [#141](https://github.com/makewheels/video-2022/pull/141) 的 `365004da` 仅改需求目录及引用，业务基线不变。
- 读取项目 README、AGENT.md、CONTRIBUTING.md、既有转码设计及验收记录、部署工作流、基础设施仓库历史部署清单。
- 扫描两个 Java 模块的 Controller 映射，产出 routes.md；逐业务检查同步调用、后台执行、内存状态、持久化、临时盘、外部命令和请求返回类型。
- 盘点 6 处有效定时任务和 1 处注释占位；重点读取转码/兜底恢复、两套 Webhook、钱包扣款、OSS 日志/清单全量处理、视频级联删除及香港 YouTube 调用路径。
- 核查官方 FC HTTP/VPC/数据库/资源上限、消息投递和 PyMongo 连接池资料。资料来源见 audit.md 和候选设计末尾。

- 本地文档检查实际通过：59 个本地链接存在；40 个 Controller 均进入清单；139 处方法映射与源码计数一致，展开为 148 条路径；6 个有效 Scheduled 计数一致；代码围栏配对及 `git diff --check` 通过。
- 命名 PR #141 的 [CI 38507189852](https://github.com/makewheels/video-2022/actions/runs/38507189852) 最终 success，转码 Worker、后端/前端/CLI/AI Agent/Android/iOS、质量门禁、构建和汇总门禁通过；API/浏览器 E2E 按流水线条件 skipped，不能说这两项实际跑通。PR 已合并为 `188ea817`；这些 Java/客户端检查不等于 Python 迁移验收。

以上检查只证明文档引用及静态盘点完整，不证明云端可用。

## 未实际执行

| 项目 | 本次状态 |
|---|---|
| Python Handler / FastAPI FC 部署与冷启动 | 入口已实现并做本地初始化对比；未部署 FC，无云端响应时间实测 |
| FC 到现有 Mongo 的连接、网络费用及 VPC | 未配置、未连接；私网可达性未确认 |
| Mongo 实时拓扑、最大输入/批次、现役索引 | 未登录线上核实；历史记录不能当当前实测 |
| 业务接口前后等价、各端 E2E | 现有用例仅为参考覆盖，本次未跑迁移用例 |
| 转码/播放/HDR/历史/YouTube 云端验证 | 本次未跑；既有转码验收不是 Python API 验收 |
| 财务重试一次性扣款、队列投递间隙崩溃 | 仅发现风险，尚未实现证明 |
| 完整 Python 替代应用构建/业务 CI、费用账单 | 隔离原型 CI 已通过，未完成业务替代/完整迁移验收，未创建付费原型资源 |
| 新旧切流、回滚与数据库恢复 | 仅计划，未执行 |

## 后续讨论已确认（2026-10-14）

- 本轮继续使用现有 MongoDB，不更换业务数据模型；未来可能考虑 TableStore，本轮不做该迁移，避免同时扩大改动。
- 响应越快越好，按轻量 Serverless 方式优化。用户未采用建议的 P95 1 秒/300ms 门槛，不再把毫秒数作为等待用户选择的事项；冷启动、Mongo 首连、真实页面和播放体验仍需实测。
- 框架、依赖和可靠任务实现由实施方调查/原型选择，不把技术方法选择交给用户。
- 迁移前后业务、接口和用户用法完全一致，无常驻保活；已有约束继续有效。
- 用户追加确认：外壳/公共业务/云与数据库适配隔离，基于阿里云但保留换云与 PG/Mongo 的替换边界；Git 唯一源码，OSS 仅存可追溯产物；按小阶段、多 PR 推进，持续维护接续记录以应对额度中断。

## S00 规划补充（2026-10-14）

- 重读官方冷启动、运行时、HTTP、实例/并发、数据库、异步任务、资源限制、代码包、版本/别名和计费文档，整理到 official-guidance.md，区分事实、取舍和未实测能力。
- P0–P4 细分为 S00–S24 的小阶段，复杂项继续 a/b 拆 PR；新增 progress.md 记录实际状态和下一步。
- 将可迁移边界和 Git→CI→OSS→FC 来源约束写入候选设计；本次仅文档，S01 分层与 S02/S03 构建发布尚未实现，不将新规则写成已完成验证。

## 待调查与有条件决策

1. 现有 MongoDB 的安全连接、跨云延迟和费用；继续使用 Mongo 没有授权迁库/采购，确需变更时再提交具体证据与方案。
2. 比较内置 Handler/FastAPI 的冷启动和兼容性，确定依赖/网络优化；这不是待用户选择的框架问题。
3. 无持续空轮询时的可靠唤醒/恢复机制；保留原有业务恢复能力，不能靠删扫描“解决”。
4. 财务幂等或可靠调度若需最小技术数据/索引变更，先设计确认；不得改用户字段、账期、金额或同步接口语义。

## S02 本地与 CI 验收（2026-10-14，专项通过）

- 从 `7facb75a` 恢复，完善 Git 白名单、requirements ZIP 绑定、依赖 METADATA 对照和 ZIP 异常拒绝。
- macOS CPython 3.12.12 / uv 0.11.7 实际 Ruff 通过；pytest 77 passed、真实 Mongo 1 skipped、既有 TestClient warning 1；500 行门禁和 `git diff --check` 通过。另在默认 CPython 3.14.4 上跑过同样 77 passed/1 skipped，但它不是正式构建环境。
- 实际验证 pyproject.toml/uv.lock-only 临时快照可执行 `uv export --locked --no-dev --no-default-groups --no-emit-project`；本地工具版本不是固定 Linux builder，不等于正式构建已通过。
- 新测试覆盖可信 SHA/commit、脏树/未跟踪拒绝、Git blob/双包白名单、源码符号链接、危险/重复/坏 ZIP、固定元数据、requirements 与依赖清单篡改、变更源码、依赖注入/输出边界及 CLI 明确拒绝。
- 独立 Linux job 固定 CPython 3.12.12 / uv 0.12.2，待 CI 验证两次 ZIP 摘要及隔离 Handler/ASGI、BSON/Pydantic native 导入。真实 Mongo 仍由原型 job 检查；API/浏览器 E2E 是否跳过单列。
- 未部署 FC，不证明 Debian 11 ABI/实际 FC 网络、性能或生产业务等价。S02 回退到 S01 `4338dfb9` 不涉及业务/数据回退。

- 首轮 [CI 38548555728](https://github.com/makewheels/video-2022/actions/runs/38548555728) packaging 在 host gate 被拒绝：setup-uv 设置 UV_PYTHON 不保证裸 python 版本。改用 `uv run --no-project --python 3.12.12`，保留严格 gate，后续结果待运行。

- 边界复查追加 `.` ZIP 路径拒绝、zlib 损坏错误包装和 CPython 实现限制；本地 Ruff/构建验证测试 35 passed。首轮 Linux 原型 job 78 passed（含隔离 Mongo）、既有 warning 1，后续新 head 完整 counts 待 CI。

### Linux 实际证据

[CI 38548901668](https://github.com/makewheels/video-2022/actions/runs/38548901668)，提交 `22ddda5951f9b86fb8de9f7ae80dba9725a68d58`，Ubuntu 22.04 x86_64 / CPython 3.12.12 / uv 0.12.2：

- packaging success：Handler/Web 各从干净 Git 对象构建两次，ZIP SHA256 各自一致；逐包源码、requirements、METADATA/manifest 校验通过；忽略 site-packages 的新进程中 Handler 和实际 ASGI HTTP 成功，BSON/Pydantic native 扩展导入通过。
- Handler：1,385,323 bytes；SHA256 `d19761ade6bc6b6400370bc2699ab2216267763bd30f18f8e72c4d3af8da659a`；仅 dnspython 2.9.0、pymongo 4.18.3 两项运行依赖。
- Web：4,748,028 bytes；SHA256 `3497049befa1cdd322ec76d50cc5c8977a1413d9d48ba870366b0fa855add5a3`；16 项运行依赖，版本清单见 packaging 日志。测试/dev/媒体工具与另一入口源码未入包。
- Linux 原型 job：Ruff 通过、79 passed（含真实隔离 Mongo）、既有 TestClient warning 1；PR API/浏览器 E2E 依据现有条件 skipped。
- 此证据对应具体代码提交；本次补写文档不进入构建输入。#148 最终 head 仍须全部必要 CI 通过才合并，最终状态查 PR。没有 FC/生产 Mongo/网络/业务迁移验收，后续 S03/S04 继续。

- S02 最终文档 head `8e0e13d2` 的 [CI 38549335594](https://github.com/makewheels/video-2022/actions/runs/38549335594) 实际 success，全部必要 job 通过，API/浏览器 E2E skipped；#148 已合并为 `42a0ebeb`。本阶段实际成果为 Linux 构建来源/回归/双包可重现，FC 发布进入 S03。

## S03 隔离发布（2026-10-14，实施中）

- 实际只读查到本机 Infisical session 已可用、既有部署 RAM 身份允许 FC API、没有 OSS 权限；北京 FC 中尚无 serverless API 函数。检查不等于 Actions OIDC 或新发布已通。
- SDK 隔离解析/方法签名核对：FC SDK 4.8.3、oss2 2.18.4。设计选择独立 OSS 前缀上传/回读验证，再传同一 ZIP 字节，不扩 FC 身份权限，不注入生产 Mongo。
- 工具/workflow/回退测试尚未完成；未发布/上传/调用隔离 FC，不宣称 S03 完成。

### S03 本地工具验收

CPython 3.12.12 / 锁定 web+deployment 组：Ruff 通过，pytest 103 passed、真实 Mongo 1 skipped、既有 TestClient warning 1；500 行门禁和空白检查通过。依赖组解析发现 pycryptodome 4.0.0 只提供 cp315 wheel，限制 <4 后锁定 3.24.1，实际 SDK 安装成功；运行 ZIP 的依赖导出排除 deployment 组。

测试覆盖不可变对象/可信 SHA、包与 OSS 篡改先于 FC 调用、固定隔离配置、拒绝外部 alias/LATEST/手工同名函数、candidate 失败不晋级、dev 失败恢复前版且冒烟、首次失败不假造旧版、可信 receipt 过期拒绝、未鉴权诊断不能通过、master/CI gate、锁定 SDK 的嵌套 body/流式 InvokeFunction 序列化和错误脱敏。这些 SDK/mock 用例不等于 FC 真实发布已成功。

当前尚无 S03 云端发布证据，PR/Linux CI 和 Actions OIDC/OSS 写权限/FC 运行时、同包晋级、实际回退仍待执行。

- S03 PR [#149](https://github.com/makewheels/video-2022/pull/149) 已创建。首轮 [CI 38554283709](https://github.com/makewheels/video-2022/actions/runs/38554283709) 原型与 packaging job 通过，但后续新 head 仍须实际检查全部必要 CI，不能把旧 head 结果冒充新提交验收。
- 云端只读 SDK 实测发现旧 FC endpoint 返回 InvalidVersion，官方 CLI 3.4.11 dry-run 回读实际 FC3 地址 `fcv3.cn-beijing.aliyuncs.com`，修正后对隔离目标 GetFunction 实际返回 FunctionNotFound。ListProvisionConfigs 对该不存在函数也返回 FunctionNotFound；创建后/冒烟前必须继续确认无预留实例配置，不能把缺函数当权限失败或反过来。
- 增加预留配置拒绝/初次发布配置缺失/receipt 保存失败回退回归。修正后的本地完整 104 passed、真实 Mongo 1 skipped、既有 warning 1；再追加故障用例后的发布与 SDK 回归 28 passed，Ruff 通过。尚未上传 OSS、创建/发布 FC。

### S03 工具 PR 最终结果（2026-10-14 22:00 接续）

#149 最新 head `7fc243c4` 的 [CI 38555210822](https://github.com/makewheels/video-2022/actions/runs/38555210822) 实际 success：Linux 原型 107 passed、既有 warning 1；packaging 和全部必要 job 通过。PR API/浏览器 E2E skipped，未冒充通过。已合并为 `2eb0065e94795073f87ca8b9bef30d9784990276`。

合并后的 [master CI 38576710009](https://github.com/makewheels/video-2022/actions/runs/38576710009) 全部 success，API/浏览器 E2E 实际运行通过；既有 Java 部署 38576709748 success。

### S03 首次 Actions 发布实测（22:08–22:16）

[隔离 publish 38577826254](https://github.com/makewheels/video-2022/actions/runs/38577826254) 使用 merge `2eb0065e`：来源 CI 门槛、FC/OSS 两组 Infisical OIDC 取密、Linux 构建和 Handler 冒烟成功；云操作 AccessDenied，workflow failed。

只读 RAM 调查确认 OSS 数据身份 video-2022-oss-data-dev 只允许 GetObject/ListObjects/GetObjectMeta/GetBucketInfo，不允许 PutObject；没有配置专用发布 role。未修改 IAM，也未换高权限身份重试。日志只含错误码，具体拒绝 API 尚无操作级证据。FC GetFunction 实际返回 FunctionNotFound；没有创建隔离函数、版本或别名，也没有真实晋级/回退通过证据。OSS 残留和账单未核实，不称零费用。S03 未全部完成，S04 未部署/未验；先推进独立 S05。

## S05.a 公共视频列表台账（2026-10-14 22:38）

基线 `53f275b8`，逐项核对 Controller/Repository/Service/VO、token/日志/异常管线及 Web、CLI、Android、iOS 调用，新增 [台账](video/public-video-list-contract.md)。确认字面关键词搜索、仅 PUBLIC 条件、独立 count、签名封面、空值与嵌套映射、GET 请求日志副作用；动态参数错误/日期与脱敏对照工具未验，S05/S07 不标完成。仅文档，git diff --check 通过，不重跑与文档无关的本机完整测试；本 PR CI 待运行。

## S05.b 离线响应对照工具（2026-10-14 22:51）

实现 [compare_responses.py](../../../serverless/contracts/compare_responses.py)，仅受控 JSON HTTP 夹具。严格字段/类型/null/数组顺序与 HTTP/业务错误比较，coverUrl 有限签名值归一化保留对象/身份/签名存在性，所有输出无响应值/未知字段名/文件路径。CPython 3.12.13 + uv 锁定临时环境：Ruff 通过，25 项 focused 用例通过，500 行/空白门禁通过；环境/缓存/测试夹具清理。首次 CPython 3.14.4 的 24 项也通过，补充有限数值边界后在 3.12 重验。CI 待跑；工具匹配不代表签名有效/生产兼容，Java 动态黄金夹具和 Python 业务均未实现。

## S05.c Java 受控 HTTP 夹具（2026-10-14 22:57）

新增 PublicVideoHttpContractTest，完整 WebApplicationContext/MockMvc、真实独立 mongod（随机回环端口）、外部服务既有 mock。JDK 21、TZ=Asia/Shanghai；源码副本、target、日志和 Mongo dbpath 均在系统任务临时目录，finally 终止本次 mongod 并清理。`mvn -q -pl video -Dtest=PublicVideoHttpContractTest -Dspring.mongodb.port=<task-port> -Dspring.mongodb.database=video-public-contract-isolated test checkstyle:check` 最终 **5 passed / 0 failed / 0 skipped**，Checkstyle exit 0，空白门禁通过。

首轮两个预期失败：负 skip 并未报错，Mongo 读取 watch=null 后 watchCount 仍为构造默认 0；依据实际结果修正黄金预期，未改业务。最终验证缺参/非整数/溢出 HTTP 200+code1、异常日志、limit0 不限条数、负 skip 第一页、PUBLIC 非 READY/可见性、字面搜索/空白/大小写/tags、分页/total、匿名/旧 token/无效 token、UTC Date+北京时间字符串、null/历史链接及请求日志。PR CI 尚待；生产、FC、实际签名与完整迁移未验。

### S05.c 首次 Linux CI 差异（23:05）

#153 CI 38585341779：后端 630 项，新增 HTTP 夹具 1 项日期失败（预期 11:04:05，实际 03:04:05）。原因是 DateUtil 在此前测试初始化并缓存 UTC 格式器，测试内改 TimeZone 不代表重新初始化进程。移除全局时区修改，按启动 ZoneId 用独立 JDK 日期格式计算期望，保持 UTC JSON 编码不变；正在分别复验 UTC 全后端与北京时间 focused，失败 head 不合并。业务与生产配置未改。

时区修正复验完成：JDK 21、真实临时 Mongo；UTC 下本机全后端 Maven/Surefire 3.5.4 汇总 **551 passed / 0 failed / 0 skipped**，Checkstyle exit 0；另一个北京时间 JVM `-Dtest=PublicVideoHttpContractTest` **5 项 focused 通过**。第二次复用临时 target，汇总目录保留第一轮报告，不能称第二轮也跑了 551。CI 使用其既有命令/测试发现方式，首轮 630 不等同本机 551；新 head Linux 全套仍须通过。所有本次临时文件/进程已清理。

## S05.d 登录/token/观看身份台账（2026-10-14 23:13）

核对 UserController/Service/Repository、VerificationCode/User、client/session、环境判定、钱包及 Web/CLI/Android/iOS 调用；六入口的参数、错误码、TTL/旧 token/副作用已记录。纠正已有 API 文档 Redis 描述，未改代码。iOS LoginScreen 的 /user/initClient、/user/initSession 未在当前 Java Controller 声明中找到，Keychain 生命周期也与 Web 存储不同；记录为差异/待动态验，不把源码盘点冒充全端登录通过。git diff --check 通过；本 PR 仅文档，不重复本机全套测试，必要 CI 待验。

S05.c 最终 Linux [CI 38586272991](https://github.com/makewheels/video-2022/actions/runs/38586272991) 对 6d9cdbcb 全部必要 job success，PR API/浏览器 E2E skipped，#153 合并为 7ff9a3f1。S05.e 独立测试分支已保存15cceab6（6项focused通过），不混进本台账PR。

## S05.e 登录与观看身份真实 HTTP 夹具（2026-10-14 23:14）

新增 LoginHttpContractTest，JDK21/UTC、完整 HTTP/真实随机回环端口 Mongo、既有外部 mock：`mvn -q -pl video -Dtest=LoginHttpContractTest -Dspring.mongodb.port=<task-port> -Dspring.mongodb.database=video-login-contract-isolated test checkstyle:check` 实际 **6 passed / 0 failed / 0 skipped**，Checkstyle/空白通过。测试覆盖验证码复用/创建时间、码11/12、错误不消耗、正确登录覆盖旧token/清码/保留12.34钱包余额、非生产111先需记录且创建钱包、公开用户响应token清空但库仍有效、401无data/头优先query、client/session每次持久化IP/UA。所有源码/target/dbpath/log在系统任务临时目录，finally结束mongod并清理；生产判定/TTL删除时机/并发恢复未验，CI待跑。

### S03 对象残留只读核验（23:21）

现有 OSS 数据身份通过 oss2.ObjectIterator 完整分页列出 `video-2022-dev/serverless/releases/2eb0065e94795073f87ca8b9bef30d9784990276/`：0对象。没有写入/删除或扩大权限；不推断其他前缀或整个bucket无残留，账单仍未验。独立拟议角色 video-2022-serverless-release-oss 的只读 GetRole 实际 EntityNotExist.Role。身份/网络阻塞仍成立，未部署FC/未执行真实回退。读取环境/缓存/密钥仅在受限系统临时任务与内存中，已清理。

S05.d #154 最新 a1fcefd1 的 CI 38587849569 success 后已合并为 fc54aee1；S05.e #155 首 f2c184e4 的 CI 38588504819 全部必要job success（PR E2E skipped），同步master文档后等待新head CI，不把旧CI代替新head。

## S03.b OSS 上传前提与候选权限（2026-10-14 23:37）

新增上传前versioning原始XML门禁和精确role/trust配置，未应用IAM。锁定oss2公开解析器对namespaced Enabled/Suspended返回None，真实SDK样本回归证实，因此不用它判断安全状态；仅复用认证请求路径并有界/严格解析官方XML。CPython3.12.13/web+deployment锁定临时环境完整回归 **155 passed / Mongo 1 skipped / 既有warning1**，Ruff/500行通过。首轮暴露状态/namespace假设失败已修正，最后补充属性式未知状态拒绝用例后，focused **25 passed**，Ruff/500行/空白门禁通过。临时环境已清理，无云端发布/身份代入/回退证明。候选角色缺失和OSS 0对象证据在S05.e记录/PR #155中，最新head CI仍需查询。

S05.e #155 最新f8fe8541 的 CI38589941727 全部必要项success后合并12092139，PR E2E skipped。S03.b 上传保护/候选权限已同步该master，未改变IAM或生产bucket，实际云端权限和晋级/回退仍阻塞。

## S05.f 生产判定与 TTL 索引（2026-10-14 23:55）

JDK21/UTC、真实随机回环端口 mongod、完整 HTTP、EnvironmentService 未mock：ProductionLoginHttpContractTest **3 passed / 0 failed / 0 skipped**，Checkstyle/空白通过。TestPropertySource 将实际读取的配置设prod，同时显式固定回环测试URI/库，清库前确认名称，未读真实生产Mongo。验证码111被拒且保留记录，1234成功清码；实际实体注解索引在隔离库创建/回读：verification_codes、phone唯一、createdAt expireAfterSeconds=600。配置/索引证据不等于TTL后台删除或FC生产部署；并发恢复未验。构建/日志/dbpath均系统临时目录，finally结束进程并清理；CI尚待。

S03.b #156 最新01198f60 的 CI38591679417 全部必要项success，合并8a6b5304，PR E2E skipped；仅工具/候选权限配置验收，真实IAM/发布仍未通过。S05.f #157同步该master后需要新head CI。

## S06.a 旧用户读取用例/端口与黄金对照（2026-10-15 00:20）

新增纯Users/UserReads/UserSnapshot和通用HTTP值编码，按旧token/公开ID读取；返回快照清空token不写库，原始token不规范化，存储异常不伪装为未找到，日期UTC毫秒/13字段/null保留。未装配Mongo适配器或业务路由，原型仍404这些路径，不称完整用户API迁移。

Git Java测试在真实临时Mongo/完整HTTP/JDK21/UTC生成4份固定响应，4passed/Checkstyle通过。首对照4项失败来自导出器默认遗漏Map null，已改显式保留并断言回读与实际body一致，重新生成后4份Python对照通过；未改变Java业务或删掉Python空字段。锁定CPython3.12.13 web+deployment临时环境完整 **165 passed / Mongo1 skipped / 既有warning1**，Ruff/500行/空白通过，架构依赖门禁/原接口404保护通过。源码副本/依赖环境/target/dbpath/log均清理，持久的4份合成样本在serverless/contracts/user-read；CI待验，生产/FC网络/完整日志管线未验。

## S06.b1 旧用户原始 BSON 基线（2026-10-15 03:05）

- 基于master39af8559，真实回环独立临时mongod，源码/构建/日志/数据库均系统任务临时目录，finally终止自建进程并清理。JDK21/TZ=UTC，mvn -q -pl video -Dtest=UserMongoReadContractTest（临时Mongo端口/库覆盖）test checkstyle:check：3 tests / 0 failures / 0 errors / 0 skipped，退出0。
- 缺失字段保留构造默认，显式null清空；ID和数值转换见[user-mongo-matrix.md](user/user-mongo-matrix.md)。初稿null假设失败，标记逐样本复核后修正断言；未修改运行代码。测试后仅移除诊断输出/改准确方法名。
- S06.a #158必要CI38597432860全部通过，PR API/浏览器E2E按条件skipped，已合并39af8559；合并master CI38620293672及既有Java部署38620293649当前运行中。本阶段未验证Python适配器/生产数据/FC网络，不重复失败发布。

## S06.b2 Mongo只读适配器（2026-10-15 03:18）

- 本地CPython3.12.13，锁定web/deployment组，系统任务临时env/cache/pytest/dbpath；独立自建回环mongod，finally终止进程/清理目录，测试独立随机数据库finally删除。完整pytest：176passed/0skipped/1既有Starlette warning，3.74s。Ruff/500行/空白通过。初次仅import排序门禁失败，修正后才跑完整套件。
- 新增10项Python测试：真实Mongo四份Java黄金响应、缺失/null、ObjectId不回退、数字/类型敏感token、错误传播/惰性、未验证BSON固定消息。完整套件含既有真实Mongo诊断测试；没有用skip代替本地数据库通过。
- S06.b1 #159 CI38620516871必要项全部通过后合并286c3e7d，PR E2E skipped。#158合并master CI38620293672：浏览器79passed/1failed，频道加载等待locator strict mode匹配2元素；Java部署38620293649 success。最新master CI38622137273仍须查询，不将PR跳过的E2E写成通过。
- 未装配路由/生产Mongo/FC网络；不支持的BSON仍为兼容缺口而非新增业务规则，详见user-mongo-reads.md。

## 独立频道浏览器等待修复（2026-10-15 03:33）

- master39af8559的CI38620293672实际失败日志显示同一页loading div与错误toast同时存在，or_匹配2元素导致strict mode。后续master286c3e7d的CI38622137273和部署38622137369均success，说明该失败并非每次出现，不掩盖旧结果。
- 按[Playwright Locator.or_官方说明](https://playwright.dev/python/docs/api/class-locator#locator-or)处理多匹配，并先filter(visible=True)避免隐藏的第一候选挡住可见状态。保留三个候选和原10秒等待，仅改test/browser/test_channel.py，不改业务。
- 本机Playwright1.58.0+独立headless系统Chrome，实际调用修改前/后的测试方法（导航用固定UTF-8 HTML拦截，不访问生产）：旧写法在loading+toast共存确定复现strict mode；新写法loading/error/content单独、两者共存、首候选隐藏共5种状态通过；无候选仍TimeoutError。此为定位器定向浏览器验证，不是完整应用E2E。AST/500行/空白通过。
- 临时验证程序首轮回调参数误绑定Request、第二轮缺UTF-8 charset均失败，修正验证程序后上述结果才通过；没有为修复验证程序修改应用或继续放宽断言。依赖/env/缓存均任务系统临时目录并finally清理，浏览器/page均finally关闭，无持久回归脚本。
- S06.b2 #160 f5640c6a，CI38622565458必要项全通过后合并9fa11d75；PR API/浏览器E2E skipped。其master CI38624255599/部署38624255442仍须按最新查询，不沿用其他head证据。

## S06.c1 资料/频道/头像 HTTP 基线（2026-10-15 03:49）

- 基于master2d9cf7f0，JDK21/UTC，继承BaseIntegrationTest，真实Spring MockMvc/自建回环临时mongod，OSS为既有mock；源码/target/log/dbpath均系统任务临时目录，finally终止自建进程/清理。mvn -q -pl video -Dtest=ProfileAvatarHttpContractTest（临时Mongo端口/库覆盖）test checkstyle:check：6tests/0failures/0errors/0skipped，5.119s，退出0。
- 覆盖UTF-16长度/无trim/缺失字段清空、受保护资料401、频道与本人资料签名24h/历史回退/不写回token与URL、头像重复创建、凭证类型与owner顺序/31/33/34、完成对象检查与重复通知、现有匿名头像路由缺口。无实际STS或OSS上传，全部固定合成记录。
- 初稿用模型save(null)构造计数样本时本人资料实际返回0，与原始BSON显式null基线不一致；明确用原始BSON $set null构造后5项通过，再加入匿名路径实际验证，最终6项通过。没有修改业务或降低null断言。
- #161 head748bdd06 CI38624666455必要项全通过后合并2d9cf7f0，PR E2E skipped。#160合并master CI38624255599和部署38624255442均success；新master CI38626349934/部署38626350038须查最终结果。
- 见[profile-avatar-contract.md](user/profile-avatar-contract.md)。本阶段只固化旧接口，Python对应业务/完整请求日志、客户端设备、生产凭证与云网络均未验；S06未完成。

## S06.c2 资料/频道纯读取与Java黄金对照（2026-10-15 04:03）

- 基于masterf98e91e2，扩展既有UserReadGoldenHttpContractTest；JDK21/UTC/真实Spring MockMvc及回环独立临时Mongo，OSS仍mock。9tests/0failure/0error/0skip，5.044s，Checkstyle退出0。任务临时goldens导出5份profile/channel固定响应并保留null，原4份user-read不改；持久目录只格式化新5份合成夹具。
- 本地CPython3.12.13，锁定web/deployment组；完整Python193passed/0skipped/1既有Starlette warning，3.74s；Ruff/500行/空白通过。新增纯用例对照/边界13项和真实Mongo用户读取+替代头像端口组合4项。签名24h、旧URL回退、计数/null及不写回保持；签名器返回null不偷偷回退。
- 源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod及清理；Python fixture独立随机数据库finally删除。无生产数据/OSS/STS请求。
- #162 head37ce40db CI38626919450必要项全过后合并f98e91e2；PR E2E skipped。其master CI38628443843/部署38628443893仍运行中须查最终。先前频道修复master CI38626349934/部署38626350038均success。
- 未实现头像具体适配器、完整HTTP鉴权/日志/异常语义、更新资料或实际FC网络；纯能力未装配，不能称生产迁移。详见profile-channel-reads.md。

## S06.c3 头像文件Mongo读取（2026-10-15 04:17）

- 基于master104d54a7，UserMongoReadContractTest新增File ID/key基线，JDK21/UTC/真实回环独立Mongo：5tests/0failure/0error/0skip，4.774s，Checkstyle退出0。验证物理集合file、ObjectId优先无String回退、不过滤type/owner/deleted、null/空白/整数key。
- 同一自建临时Mongo继续跑CPython3.12.13锁定web/deployment组：完整201passed/0skipped/1既有Starlette warning，3.75s，Ruff/500行/空白通过。新增8项头像文件读取边界/错误/惰性测试；4份profile/channel黄金组合从替代文件端口升级到真实user+file集合，签名仍替代。回读文件/用户确认无写回。
- 源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod并清理；Python随机独立数据库finally删除，测试只允许无凭据回环standalone。无生产Mongo、OSS或STS请求。
- #163 headd0ed7984 CI38628826927必要项全通过后合并104d54a7，PR E2E skipped；#162合并master CI38628443843/部署38628443893均success；新master CI38630544702/部署38630544827仍运行中须查最终。
- 未装配路由/实际签名，未穷尽File其他字段/异常BSON转换，完整HTTP上下文/日志/生产网络未验。见avatar-mongo-reads.md，不能称S06完成。

## S06.d1 HTTP身份上下文与请求日志基线（2026-10-15 04:33）

- 基于master0ca7e09c，JDK21/UTC/真实Spring MockMvc+隔离自建回环mongod，RequestContextHttpContractTest初5项通过，再补日志排除路径的绑定错误验证，最终6tests/0failure/0error/0skip，5.109s，Checkstyle退出0。
- 覆盖header/query首值与大小写、空串回退/空格不trim、受保护401在RequestLog前拒绝且无data/无日志、公开业务错误与成功POST/畸形JSON最终状态落库、body未捕获、remoteAddr不被本夹具XFF覆盖、两上下文清理、/file/access及/heartbeat/add错误请求跳过保存。全部固定合成身份，未重放生产访问/心跳。
- 已确认旧日志原样存header/query（含合成token），不是脱敏证明；生产日志/真实凭据未读取。日志保存失败、异步/跨线程、代理/FC元数据和OAuth/admin等路径未验；详见request-context-contract.md。
- 源码/target/log/dbpath均系统任务临时目录，finally终止自建mongod并清理。运行代码/Python未改，没有无理由重复完整Python套件。
- #164 head61ff5e55 CI38630860497必要项全通过后合并0ca7e09c，PR E2E skipped。#163合并master CI38630544702/部署38630544827均success；新master CI38632657026/部署38632657032仍运行中须查最终。

## S06.d2 多值请求元数据与局部身份（2026-10-15 04:48）

- 基于mastere514ff69，扩展RequestContextHttpContractTest空token HTTP边界：JDK21/UTC/真实Spring管线及回环隔离Mongo，7tests/0failure/0error/0skip，5.172s，Checkstyle退出0。确认空header无参数仍查询并可匹配存储空token，与完全无token不同；未访问生产身份。
- CPython3.12.13锁定web/deployment组，完整Python217passed/0skipped/1既有Starlette warning，3.77s；Ruff/500行/空白通过。新增15项纯元数据/身份验证及1项真实Mongo组合；40请求/4测试线程身份不串，仅纯用例并发证明。
- 元数据拷贝重复序列、header忽略大小写/参数大小写敏感、空/无token不同、首值与原query保留、异常后请求与repr隐藏原凭据均验证。现有外壳/HTTP Request未改，不声称完成协议多值采集或同步日志。
- 源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod并清理；Python随机独立库finally删除。无生产日志/真实凭据/OSS请求。
- #165 headc4f77f86 CI38633115869必要项全通过后合并e514ff69，PR E2E skipped；#164合并master CI38632657026/部署38632657032均success；新master CI38634877692/部署38634877557仍运行中须查最终。详见request-identity.md。

## S06.d3 ASGI多值元数据转换（2026-10-15 05:03）

- 基于master2017e3e5，仅新增未装配ASGI采集能力。ASGI官方规范已读，Starlette Requests网页502未取回，不冒称成功阅读；本地锁定接口实际运行验证。
- CPython3.12.13锁定web/deployment组，完整Python225passed/0skipped/1既有Starlette warning，3.68s；Ruff/500行/空白通过。新增8项含真实TestClient重复header/query→身份解析，plus/百分号/空值、raw路径/URL/peer、缺字段/非ASCII原URI/POST表单未支持固定错误、JSON不消费body。所有数据固定合成，无真实身份请求。
- 原型入口/HTTP Request/FC未改，表单合并/裸问号区别、代理/IPv6/真实服务器/FC尚未验；详见asgi-request-metadata.md。不能称完整HTTP或网络通过。
- 自建回环Mongo支持原回归，随机测试库finally删除；env/cache/dbpath/log/pytest均系统任务临时目录，finally终止进程并清理，无生产数据/OSS调用。
- #166 head063a0e1d CI38635180591必要项全通过后合并2017e3e5，PR E2E skipped；#165合并master CI38634877692/部署38634877557均success；新master CI38636953114/部署38636952960仍运行中须查最终。

## S06.d4 日志持久化故障语义（2026-10-15 05:17）

- 基于master175ff4eb，JDK21/UTC/真实Spring MockMvc与独立回环Mongo，MockitoSpyBean仅对save(RequestLog)或findOne(Query,User.class)注入固定IllegalStateException；其他业务操作真实执行。RequestJournalFailureHttpContractTest：3tests/0failure/0error/0skip，4.635s，Checkstyle退出0；500行/空白通过。
- 日志afterCompletion save失败仍HTTP200/code0，业务更新保留，无requestLog文档；UserHolder清空但RequestLogContext残留，同线程下一次401仍保留同一对象。身份查询在日志前失败则HTTP200/code1/未知错误，无日志/两个上下文空。afterEach明确清理残留和隔离库，避免污染其他测试。
- 此为方法故障注入，不是真实网络故障/不确定写入或生产日志审计。只用合成身份，未改运行代码，未重跑无关Python完整套件。源码/target/log/dbpath均系统任务临时目录，finally终止自建mongod并清理。
- #167 head4f8d788f CI38637312136必要项全通过后合并175ff4eb，PR E2E skipped；#166合并master CI38636953114/部署38636952960均success；新master CI38639010341/部署38639008711仍运行中须查最终。详见request-journal-failure.md。

## S06.d5 普通请求生命周期与汇报准备（2026-10-15 05:39）

- 基于master708ac2b8，JDK21/UTC/真实旧Spring MockMvc+隔离回环Mongo，UserReadGoldenHttpContractTest 11tests/0failure/0error/0skip，4.820s，Checkstyle退出0；新增401与通用绑定错误黄金响应（原9份值不变）。同步日志替代端口及两个黄金HTTP状态/contentType/body完整对照。
- CPython3.12.13锁定web/deployment组，完整Python235passed/0skipped/1既有Starlette warning，3.74s；Ruff/500行/空白通过。初次仅签名行121字符lint失败，换行后只重跑Python检查，未重复Java。新增10项顺序/两次查询/首次身份/拒绝/异常/日志失败/排除路径/时间差/域映射验证。新HTTP层依赖边界通过。具体日志存储/路由/真实平台尚未装配。
- 源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod与清理，随机测试库finally删除。无真实日志或生产请求。
- #168 CI38639197445 attempt1后端Maven插件4.0.3解析失败、未进测试；网页工具未取回官方POM，但curl官方地址实测HTTP200。gh run rerun --failed一次，attempt2必要项全部success后合并708ac2b8，PR E2E skipped。
- #167 master CI38639010341 success；部署38639008711 attempt1及失败job单次重试attempt2均因镜像代理docker.m.daocloud.io返回Bad Gateway无法解析Caddy，未直接改服务器，未继续重试，也未据此断言生产状态。原有deploy并发group=deploy/cancel-in-progress=false，后续新master部署按队列查询。
- 调度report.py新增六分类、最新验收摘录、固定Git提交证据链接、API失败不冒充PR数0，PR查询扩大100条避免本夜记录截断。独立headless Chrome对临时HTML实际点击print（替代window.print确认调用）/详情、证据链接、1280与390宽整页无横溢、print CSS隐藏按钮，全部通过；未提前调用/usr/bin/open，06:05之后实际浏览器显示仍待核验。临时HTML/依赖/缓存finally清理，脚本为用户授权的持久调度配置，不含密钥。

## S06.e1 资料更新纯用例与Mongo写入（2026-10-15 05:49）

- 基于masteraf2c068f，JDK21/UTC/真实旧Spring HTTP与自建回环隔离Mongo，UserReadGoldenHttpContractTest 14tests/0failure/0error/0skip（4.968s）与UserMongoReadContractTest 6tests/0failure/0error/0skip（0.136s），Checkstyle退出0。新增3份资料更新Result夹具及ObjectId更新/显式null/零匹配不upsert基线。
- CPython3.12.13锁定web/deployment组，完整Python247passed/0skipped/1既有Starlette warning，3.78s，Ruff/500行/空白通过。新增9项纯更新/响应对照与3项真实Mongo：仅nickname/bio/updateTime、缺失清空、保留凭据/头像/创建时间、ObjectId不回退、零匹配不插入、拒绝不改变记录。全部写入随机隔离测试库，无生产双写。
- 端口普通datetime/字符串，无框架或数据库类型；具体适配使用既有provider/连接池，不新增应用重试。JSON类型绑定/非法编码/完整鉴权日志与不确定写入仍未验，见profile-update.md。当前入口/业务路由未变。
- 源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod并清理，测试随机库finally删除。无生产用户或OSS调用。
- #169 headf85cae57 CI38641932763最后Worker完成后必要项全通过合并af2c068f，PR E2E skipped；#168合并master CI38641368850/Java部署38641369038均success。#167部署两次失败仍为历史证据，不能改写成成功；后续新部署已通过。新master CI38642888158/部署38642888150仍运行中须查最终。

## S06.e2 资料更新JSON绑定（2026-10-15 06:04）

- 基于masterca38fea1，JDK21/UTC/真实Spring MockMvc与自建回环隔离Mongo，ProfileAvatarHttpContractTest 8tests/0failure/0error/0skip，4.942s，Checkstyle退出0。新增2项测试覆盖整数/布尔与未知字段、7种非法容器/正文输入，断言HTTP200/code1/未知错误及昵称/简介/updateTime不变。未改运行代码，未无理由重跑Python套件。
- 源码/target/log/dbpath均系统任务临时目录，finally终止自建mongod并清理。无生产请求/真实OSS。数值词法/其他类型/编码未验证，见profile-json-binding.md。
- #170 CI38643314470必要项全通过后合并ca38fea1；#169合并master CI38642888158/部署38642888150均success；新master CI38644545566/部署38644545434待查最终。

## S06.d6 Mongo同步日志适配（2026-10-15 06:19）

- 基于masterdb56fbe1，JDK21/UTC/真实Spring HTTP+自建回环隔离Mongo，RequestContextHttpContractTest 7tests/0failure/0error/0skip，4.565s，Checkstyle退出0。新增原始BSON ObjectId/Date/Long/Integer、无_class、空字段省略、大小写重复header首值断言。
- CPython3.12.13锁定web/deployment组，完整Python253passed/0skipped/1既有Starlette warning，3.82s；Ruff/500行/空白通过。6项新增覆盖实际BSON/空query/负耗时、生命周期保存/401及排除、provider失败保留业务写与响应、未验证含点header的固定失败门槛。首次lint读取到修改前122字符长行失败，换行后仅重跑Python，Java未重复。
- 仅随机隔离库，所有源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod及清理，随机库finally删除。日志异常是方法注入，不是真实网络故障；无生产日志或业务路由装配。详见mongo-request-journal.md。
- #171 CI38645020667必要项全通过后合并db56fbe1；PR E2E skipped；#170 master CI38644545566/部署38644545434均success。新master CI38646352161/部署38646352029须查最终。
- 06:05:08调度成功调用/usr/bin/open并写browser-opened.json；实际HTML六类状态/#171/固定提交链接已查。浏览器技能依赖node_repl js/工具搜索均不可用，因此实际屏幕显示未验，不以标记冒充可见UI。此前独立headless交互布局QA单列，未通过AppleScript/CDP绕过浏览器技能。

## S06.d7 特殊header日志边界（2026-10-15 06:32）

- 基于master44adaba1，JDK21/UTC/真实Spring+回环隔离Mongo，RequestJournalFailureHttpContractTest 5tests/0failure/0error/0skip，4.634s，Checkstyle退出0。新增含点/$前缀header两项没有注入Mockito异常：X.Fixture日志不落库但资料写成功、HTTP200/code0、旧上下文残留；$fixture原名落库且上下文清理。
- CPython3.12.13锁定web/deployment组，完整Python255passed/0skipped/1既有Starlette warning，3.84s；Ruff/500行/空白通过。新增实际Mongo的$名落库和含点名生命周期保留业务成功/写入、不落日志对照；固定诊断不含原始header值。无生产日志、无实际网络故障、无入口装配。其他特殊键未穷举。
- 所有源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod并清理，随机库finally删除。未修改Java运行逻辑或旧日志安全规则。
- #172 CI38646677594必要项全通过后合并44adaba1（PR E2E skipped）；#171 master CI38646352161/部署38646352029均success；新master CI38648114989/部署38648115203须查最终。

## S06.f1 资料读取ASGI组合（2026-10-15 06:46）

- 基于master55263bf9，CPython3.12.13锁定web/deployment组，完整Python264passed/0skipped/1既有Starlette warning，3.92s；Ruff/500行/空白通过。新增9项测试专用Starlette/TestClient进程内HTTP：5份Java黄金响应、3种401及日志失败/后续身份隔离。真实Mongo读user/file、写requestLog，签名仍替代；用户/文件文档调用前后不变。
- 未改Java/黄金文件，不重复Java套件。没有网络TCP/代理或FC实测；必需参数/方法404/JSON更新/完整异常不在本次覆盖，测试路由不接入现有Application/web/FC。详见profile-http-composition.md。
- 源码无临时中转文件；环境/cache/dbpath/log/pytest均系统任务临时目录，finally终止自建mongod与清理，随机隔离库finally删除。仅固定合成身份/日志，无生产读写或OSS调用。
- #173 CI38648327035必要项全通过后合并55263bf9（PR E2E skipped）；#172 master CI38648114989/部署38648115203均success。新master CI38649789900/部署38649789809待查最终。

## S06.e3 资料JSON解码（2026-10-15 07:03）

- 基于master01856f2f，JDK21/UTC/真实旧Spring HTTP+回环隔离Mongo，ProfileAvatarHttpContractTest最终10tests/0failure/0error/0skip，5.196s，Checkstyle退出0。小数/指数词法、重复字段每次类型/最终长度语义、第二根对象/尾随垃圾拒绝且不写资料均固化。
- 首次数字探测9项通过；扩展尾随内容后首次10项有1失败，推翻“忽略尾随内容”的探测假设，按实测修正Java期望/Python解码并完整复验后通过。初版Python281项不作为最终验收。
- 最终CPython3.12.13锁定web/deployment组，完整Python282passed/0skipped/1既有Starlette warning，3.97s，Ruff/500行/空白通过。新增18项，包括7种实际隔离Mongo解码后更新、10种绑定失败及重复字段先绑定后长度校验。未装配入口/正式更新管线；编码与极端输入边界见profile-json-decoder.md。
- 所有源码/target/log/dbpath/env/cache/pytest均系统任务临时目录，finally终止自建mongod并清理，随机库finally删除。只固定合成资料，无生产更新/双写或OSS调用。
- #174 CI38649966353必要项全通过后合并01856f2f（PR E2E skipped）；#173 master CI38649789900/部署38649789809均success。新master CI38651370309/部署38651370246须查最终。

## S06.f2 更新资料ASGI组合（2026-10-15 07:17）

- 基于master24377e59，CPython3.12.13锁定web/deployment组，完整Python297passed/0skipped/1既有Starlette warning，4.04s；Ruff/500行/空白通过。15项新增TestClient进程内POST/线程池同步用例组合：4种成功、2种长度、6种绑定、2种鉴权拒绝、1种日志失败后续身份隔离，既有Java黄金status/contentType/body完整对照。
- 真实Mongo仅3字段更新及日志落库；观察包装器委托真实适配器，成功/日志失败均业务更新恰好1次，绑定/长度/拒绝0次。未改Java或黄金，不重复Java套件。无生产资料/双写、无正式入口装配或网络/FC实测，其他编码/流式正文时机等边界详见profile-update-http.md。
- env/cache/dbpath/log/pytest均系统任务临时目录，finally终止自建mongod并清理，随机库finally删除。
- #175 CI38651719556必要项全通过后合并24377e59（PR E2E skipped）；#174 master CI38651370309/部署38651370246均success。新master CI38652998286/部署38652998328待查最终。

## 夜间验收记录收尾（2026-10-15 07:31）

- #176 headfaf37bd6必要CI38653142301全部成功后合并，PR两个E2E按既有条件skipped；#175 master CI38652998286/部署38652998328均success。新master CI38654503711/部署38654503779待查最终，不能从历史成功断言当前新head已通过。
- 新增night-review.md，逐项区分已交付库/隔离HTTP组合、未部署/阻塞、失败历史与未开始项目，给出恢复/回退边界。纯文档变更，不重复Java/Python完整套件；最近完整Python297passed/0skipped/1既有warning。
- 报告系统打开标记06:05:08、文件与独立headless QA证据分开，屏幕实际显示仍未验。工作区/PR/CI只读核对后保存；没有生产切流/迁库或权限扩张。

## S08.f 文件访问旧HTTP契约（2026-10-15晚间）

JDK21、真实Spring MVC/回环随机Mongo，FileAccessHttpContractTest9passed/0failed/0error/0skipped、Checkstyle通过；异步真实故障不注入，latch等待后清库。首次对外过期详情假设失败，按实际通用message与exceptionLog详情修正后全套复验。302 Content-Type与JSON正文固定；未修改运行计费规则或调用真实OSS。详见file-access-contract.md。

## S08.e 统一后端播放装配（2026-10-15 晚间）

真实回环Mongo、CPython3.12.13完整465passed/0skipped/1既有Starlette warning、Ruff通过；新增6项，私密观看信息→主→子清单只落3条日志，拒绝与既有用户路由正常，无用户/视频/client写入。配置缺失时无Mongo访问。未改Java业务，不重复Java测试。测试env/db/log/cache均系统临时目录，finally终止Mongo并清理。未验证真实OSS/网络/FC，见backend-watch-routing.md。

## 文档/分支整理（2026-10-15）

43份现有主题文档用git mv分类，根目录保留README/requirements/plan/progress/verification五份；更新所有可解析相对链接和当前仓库路径，固定SHA历史URL不改。新增总体阶段清单与主题索引；文档链接和文件保留检查另记。远端API刷新后为7分支，删除2个已被#192覆盖的关闭PR分支后5个，本地历史引用仅prune缓存，未删主干代码。

整理本机检查：181个相对文件链接均存在，原有48份文档全部保留（唯一主题文件/根README），根目录仅五个入口，git diff --check通过；固定SHA证据URL未改写。无业务运行代码变更，不重复业务套件。

### GPU按需构建的实际CI对照

用户原job116394017733共7分8秒，镜像编译步骤6分4秒；#199纯文档首轮CI38731532874的Worker job116410228932为59秒，Buildx/镜像构建/镜像验证三步skipped，Worker与函数测试仍成功。首次旧缓存策略导出926.1秒的额外开销保留，#198已改仅主干写cache。此为实际job对照，不推算所有后续运行固定耗时，主干冷缓存仍可能较慢。

## S12.a 持久化故障基线（2026-10-15晚间）

JDK21/自建回环随机端口Mongo，手工装配Repository/Submitter无Spring调度，FcSubmissionPersistenceTest 2passed/0failed/0error/0skipped，Checkstyle通过。认领前持久化后合成中断，重建后同attempt成功提交1次；派发后合成中断，真实回读SUBMITTED完整快照，重建后总提交仍1、原始Mongo文档不变。无真实进程崩溃/云受理/自动扫描证明。构建/db/log系统临时目录finally清理，见task-submission-persistence.md。

## S08.g 文件重定向纯能力（2026-10-15晚间）

真实回环随机Mongo/CPython3.12.13完整486passed/0skipped/1既有warning、Ruff通过，新增21项。验证时间先于HMAC/存储、签名绑定上下文、ObjectId不回退String、三小时TTL、缺失/null/空/空白/数字key与不按owner/type/deleted筛选；签名失败不重试。所有环境/db/log/cache位于系统临时目录，finally停止Mongo并清理。无实际OSS、计费、HTTP或FC装配，见file-redirect.md。

最终分类检查（20:14）：202个相对文件链接存在，最新master原有51份文档均保留，46份主题归类后根目录仍仅五入口，固定SHA证据URL逐份比对未改写。校正两份设计页的过期状态，旧续验标历史快照。PR#199新head检查与合并状态以GitHub实际查询为准。

## 2026-10-16 S09.a

旧心跳/进度真实MVC+独享回环Mongo10passed/0skipped，Checkstyle通过；未改Java运行代码，无生产写入。详见[心跳契约](playback/heartbeat-progress.md)。仅固定迁移基线，不代表S09实现完成。

## 2026-10-16 S09.b

真实旧Java HTTP/BSON11passed/0skipped（含Checkstyle）；完整Python503passed/0skipped/1既有warning，Ruff/500行/空白通过。新17项包含真实隔离Mongo，不连接共享/生产库。首次_class假设错误已由旧HTTP证据纠正并复验；详细范围见[心跳/进度](playback/heartbeat-progress.md)。未装配心跳/生产HTTP/FC。

## 2026-10-16 S09.c

Java旧HTTP/BSON14passed/0skipped，Maven/Checkstyle通过；完整Python516passed/0skipped/1既有warning。详见[心跳/进度](playback/heartbeat-progress.md)的Decimal128/ID/日期与组合失败验证。Ruff换行问题纠正后单独复验，运行行为未改。业务入口/JSON绑定/FC尚未验。

## 2026-10-16 S09.d

旧播放会话真实MVC/Mongo6passed/0skipped，Checkstyle成功；完整Python529passed/0skipped/1既有warning，Ruff/500行/空白通过。新增13项真实Mongo覆盖普通会话生命周期和写后合成异常不重试。详见[会话](playback/playback-sessions.md)区分旧HTTP实测与源码/新实现验证；不是生产/FC/完整S09验收。

## 2026-10-16 S09.e

旧观看历史真实MVC/Mongo5passed/0skipped，Checkstyle成功；完整Python541passed/0skipped/1既有warning，Ruff/500行/空白通过。新增12项真实Mongo包括实际clear后合成故障不重放；旧匿名接口仅隔离记录，不在生产重放。详见[历史](playback/watch-history.md)。无HTTP/生产入口或真实签名验收。

## 2026-10-16 S09.f

旧历史/进度MVC/Mongo6passed/0skipped、Checkstyle通过，4份全文夹具；完整Python552passed/0skipped/1既有warning，Ruff/500行/空白通过。首次夹具导出丢null的4项失败已纠正并全量复验。11项新增ASGI/Mongo链路见[历史HTTP](playback/watch-history.md)。未安装既有入口，不是TCP/FC/完整S09验收。

## 2026-10-16 S09.g

旧观看日志真实MVC/Mongo6passed/0skipped、Checkstyle/500行/空白通过；首次Integer读取错误已由实测Long修正。仅固定合成IP响应/指定异常，Python未改不重跑全量（最近552项）。详见[观看日志](playback/watch-log.md)。master38798471887一次失败后受证据支持的单次失败任务重试attempt2成功，首次失败保留。

## 2026-10-16 S09.h

旧观看日志HTTP/Mongo9passed/0skipped、Checkstyle通过，完整Python564passed/0skipped/1既有warning，Ruff/500行/空白通过。首次copy依赖触发架构门禁，移除后保持原门禁并全量复验。12项新增真实Mongo+合成IP包括两阶段失败、Int64、递归Decimal128/含点键、ObjectId规范化；详见[观看日志](playback/watch-log.md)。具体云IP/缓存/HTTP/FC仍缺，未写生产。

## 2026-10-16 任务编号与总表维护

对照GitHub确认#200–#207均已合并，标题补[S09.a]–[S09.h]；S09按14项固定看板，25个大阶段计数3/2/6/14保持一致。仅文档，diff --check及本地相对文件链接检查；未重复业务测试，最近完整Python564项。真实FC/全端完成度不以PR数量计算。

## 2026-10-16 S09.i（09/14）

旧IP实际Mongo6项+既有IpService4项共10passed/0skipped、Checkstyle通过；完整Python581passed/0skipped/1既有warning，17项新增实际Mongo/本机HTTP，Ruff/500行/空白通过。首轮独享Java mongod关闭TTL监视器，最终默认开启并显式隔离presence测试索引也10项通过；索引metadata不代表物理过期删除；外部IP全替代，无真实收费/生产缓存写入。详见[IP与缓存](playback/watch-log.md)。

## 2026-12-27 真实 SCF Web/CLI 端到端探针（版本 20）

本机 Chrome（Playwright）经同源代理访问真实 `https://serverless.oneclick.video`，后端临时指向独立测试库 `video_2022_webprobe`（真实公开视频 `v_2924793900001485` / `watchId=2UCFQ8`、720p 完成转码与 19 个 tsFile 种子）。所有 API 经真实函数 URL（query 键全小写）返回 `code:0`：公开列表、资料、clientId/sessionId、getWatchInfo、getVideoDetail、addWatchLog、评论读、playback/start|heartbeat|exit、heartbeat/add、getMyHistory。主清单 → 子清单 → `/file/access` 302 → OSS 签名 URL → 临时 TS 分片，video.js 实际解码播放（`readyState=2, currentTime≈1.96s, error=null`）；测试库写入 heartbeat 3、playbackSession 4、watchLog 3、requestLog 72。CLI `watch info/start/heartbeat/exit/progress/history` 同步通过。封面签名有效期 7200 秒、私有桶未签名 403、签名对象 200。探针后恢复只读预览 19 键、CLS 空，并删除测试库/用户/OSS 分片/本地凭据。Android 真机未验，故 M011/M102/M135/M137 仍未升为已交付。详见[腾讯云 SCF 验收记录](../deployment/tencent-scf-2026-12-26.md)。

2026-12-27 追加根因修复与真实存量媒体复验：`NoSuchKey` 并非“对象在生产数据桶”，而是 `video-2022-dev` 的 37 天 `Expiration` 生命周期规则已删除历史对象（`video-2022-prod` 也有 135 天规则且为空桶；两桶均未开启版本控制）。已从两桶生命周期规则移除 `Expiration`（保留 IA 转储与 `AbortMultipartUpload`），GET 回读确认；历史已删对象不可恢复。随后用桶内仍存在的真实视频 `v_3068438100001168`（`watchId=2Y9X0N`，2 档转码、474 个 tsFile、真实封面）在独立测试库 `video_2022_realprobe` 上经真实 SCF 复验：getWatchInfo `code:0`、封面签名 GET 200（141,395 B）、主清单/1080p 子清单 200、`/file/access` 302 → OSS 签名 GET 200（509,104 B），Chrome/video.js 真实播放 `readyState=4, currentTime=10.74s, duration=1419.75s, paused=false, error=null`，未上传任何临时 OSS 分片。探针后环境恢复 19 键一致、只读预览开启、CLS 空，测试库/用户与本地凭据已删除。
