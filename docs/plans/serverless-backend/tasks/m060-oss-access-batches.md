# M060 OSS 访问日志批次采集

## Java 对照

基线 `edac6944` 已包含 `70cb3ac3`，该提交移除了 Java OSS 数据桶采集任务。当前 `FileAccessLogService` 记录应用文件访问，`CreateBillTask` 和 `OssAccessFeeService` 汇总已落库的费用。

历史真源位于 `70cb3ac3^` 的 `oss/osslog` 和 `oss/service/BaseOssService.java`。

| 项目 | 历史 Java | M060 |
|---|---|---|
| 对象前缀 | `<accesslogPrefix>/<videoBucket><YYYY-MM-DD>`，文件名采用北京时间 | 按验收注入 `<logPrefix>/YYYY/MM/DD/`，日期采用 UTC |
| 时区和滞后 | 午夜按调度器时区处理 `LocalDate.now().minusDays(2)` | 跳过 UTC 当天与前两天，从三天前起可补采 |
| 分页 | ListObjectsV2 每页 1000 条，汇总整日列表后解析 | 默认 1000 条且可配，按 continuation token 逐页处理 |
| 集合 | `ossAccessLogFile` 和 `ossAccessLog`，按日志文件 key 和行 MD5 检查重复 | `ossAccessLogBatch` 持久化页和对象进度，复用现有流式解析 |

Java 无对应实现，属新增能力。这里指当前基线中的 UTC 分页进度与续跑能力。

## 实现范围

- 隔离后端显式启用后提供单日采集入口。调用方传入日志数据桶、前缀和逐行消费函数。
- 每页先持久化对象列表与下一页 token，每个对象消费完毕后保存检查点。最后一页只有全部对象处理成功才使整日完成。
- 消费端用批次 ID、对象 key 和有效行序号构造稳定的幂等键。进程若在输出后和对象进度写入前退出，重试可安全重放该对象。调用方负责触发采集与写入业务数据。

通过 `build_backend_application(..., oss_access_batches=True, oss_access_log_bucket=bucket, oss_access_log_prefix=prefix, oss_access_log_consumer=consume)` 装配。传入的时钟必须带时区。通过 `app.oss_access_batches.run_day(utc_date)` 采集单日，返回 `skipped`、`done` 或 `failed`。默认最多尝试 3 次，通过 `oss_access_log_max_attempts` 调整。页大小和滞后天数分别由 `oss_access_log_page_size`、`oss_access_log_lag_days` 控制。

Mongo 进度按数据桶和日志前缀隔离。每页保存请求 token、下一页 token 和未完成页的 key 快照。重复执行使用已保存的批次 ID；检查点更新会校验版本，旧执行者无法覆盖已推进的进度。

## 交付验证

| 门禁 | 结果 |
|---|---|
| 定向 pytest，批次、流式解析、架构边界 | 33 passed |
| 全量 pytest，当前工作区 | 793 passed、1377 skipped、14 failed、51 errors、1 warning |
| 全量 pytest，同环境 `origin/master` | 780 passed、1377 skipped、14 failed、51 errors、1 warning |
| Ruff，120 列 | 通过 |
| 文件长度检查 | 通过 |

全量测试的 65 个失败或错误用例与基线逐项一致，测试环境拒绝监听本地回环端口，影响本地 HTTP 和 MongoDB 集成测试。本次未达到全量 845 passed、零失败的验收门槛。

本地提交受文件系统权限阻塞。链接工作树的 Git 索引在主仓库共享元数据目录下，执行 `git add` 时无法创建 `index.lock`。改动保留在隔离工作区。

## PR 描述草稿

Java 无对应实现，属新增能力。当前基线已退役旧 Java 采集入口。隔离后端增加 UTC 日前缀、两天滞后窗口、OSS 分页与 Mongo 对象级续跑，复用现有流式解析并保持默认关闭。定向测试 33 项通过。全量测试与同环境基线相比新增 13 项通过，失败和错误名单一致。
