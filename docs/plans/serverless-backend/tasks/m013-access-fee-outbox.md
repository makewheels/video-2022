# M013 文件访问日志与费用可靠写入

## 差距盘点

| 已存在（文件 / 函数） | 本次新增 |
| --- | --- |
| `business/access_fees.py` 的 `calculate_access_fee` 根据访问时刻、文件大小和计费时区计算分时单价与金额。已有费用计算，缺少可靠写入。 | 恢复时以待记记录里的原始访问时刻、字节数和当时的计费时区偏移派生费用，沿用已有计算函数。 |
| `business/oss_access_logs.py` 的 `records` 流式解析 OSS 原始日志，保留行摘要和批次信息。`business/oss_access_batches.py` 的 `run_day` 及 `adapters/mongo_oss_access_batches.py` 的 `save` 提供批次检查点。缺少从一次签名重定向到日志和费用的关联。 | 待记记录、`fileAccessLog` 和 `ossAccessFee` 共享 `accessId`。OSS 批次采集与文件访问记账各自处理自己的输入。 |
| `file_access_application.py` 的 `FileAccessApplication.dispatch` 可在验签后、查文件前调用显式注入的 `FileAccessEvents.record`。默认只有重定向，通用请求日志对该路由跳过。 | 开启 M013 后，验签、查到文件并生成重定向 URL 后，同步确认待记记录，再返回 302。 |
| `adapters/mongo_file_redirects.py` 的 `MongoFileRedirectKeys.key_for_file` 读取 `tsFile.key`。适配层已有批次、任务和通知的去重与状态持久化能力，文件访问路径缺少自己的去重键和 outbox。 | `MongoAccessFeeOutbox` 保存归属快照，三个集合均用 `_id = accessId` 的 MongoDB 唯一键，采用多数派确认、仅插入写入和条件状态更新。 |
| M019 的 `business/task_events.py` 有 `TaskEvents.handle_event`、可重放的私有事件及有界扫描。M021 的 `business/task_deadlines.py` 有 `TaskDeadlines._record_failure`、尝试上限和死信证据。M022 的 `business/paid_task_guard.py` 有 `PaidTaskGuard.claim` 和 `reconcile`，用条件写入和查询确认外部受理状态。 | 复用私有事件入口、先持久化再投递、条件更新、有限重试和确认已存在结果的做法。文件访问写入使用独立端口。 |

## 归属与去重

Java `FileService.access` 验签后异步调用 `FileAccessLogService.handleAccessLog`。后者先保存由 MongoDB 分配 ID 的访问日志，`OssAccessFeeService.create` 再将该 ID 写入费用的 `accessId`。这条 Java 路径没有 IP、文件和时间窗口去重规则。

M013 新定义 `accessId` 为 JSON 数组 `[IP, fileId, UTC 分钟序号]` 的 SHA-256 十六进制摘要。IP 来自请求运行时提供的 `remote_addr`，与 Java `RequestUtil.getIp()` 的 `getRemoteAddr()` 对应。分钟按服务器接受访问的时间取整。相同 IP 和文件在同一分钟共享首次入库的快照，跨分钟可形成新访问。已入队记录重放时始终沿用原 ID。

归属沿用 Java 规则，取签名 `videoId` 对应视频的 `ownerId`，取分片大小、存储类型和所属转码的清晰度。计费沿用 `calculate_access_fee`，记录入队时的时区偏移，恢复时保留原访问时刻及对应档位。

## 运行和恢复

在隔离装配中同时传入 `file_redirects` 和 `access_fee_outbox=True`。待记记录写入 `accessFeeOutbox`。签名错误、文件不存在或无法生成重定向 URL 时没有待记写入。待记写入确认失败时，该请求无法返回成功重定向。

通过 `application.handle_event({"action": "access-fee-recover", "limit": 100})`，或私有 FC 事件调用同一处理逻辑。扫描按 `updatedAt` 优先处理较早的待记记录。单条处理依次确认日志、费用及 outbox 完成状态。进程中断或写入回执丢失后，下一次扫描可复用已存在的结果，费用状态等后续变更也会保留。

- `pending` 保留待记快照。捕获的失败递增 `attempts` 并保存截断后的 `lastError`。中断且来不及更新状态时，记录仍可恢复。
- `done` 表示两条结果均已确认，保留最近一次失败证据。
- `failed` 表示达到三次尝试，保留快照、尝试次数与错误，自动扫描跳过该记录。
- 空扫描只读取 outbox，不发出插入、更新或建索引操作。

默认装配关闭 M013。隔离调用方显式触发恢复事件，当前改动没有部署定时器。

## 本地验证

- M013、费用计算、原文件访问路由、模块边界及后端运行时相关测试共 72 项通过。新增用例覆盖重复请求、私有事件重放、并发插入、响应后费用失败、写入回执丢失、进程中断、尝试上限和空扫描。
- 使用项目现有环境运行全量测试。开工基线 848 passed、14 failed、51 errors，改动后 864 passed、14 failed、51 errors。失败及错误用例相同，当前沙箱拒绝监听本机端口，完整门禁的 0 failed 未验证。
- 沙箱禁止向默认 uv 缓存加锁。Ruff 和文件长度检查均以 uv 无缓存模式通过。pytest 的 uv 离线无缓存模式无法解析临时依赖，因此测试使用项目现有环境。
