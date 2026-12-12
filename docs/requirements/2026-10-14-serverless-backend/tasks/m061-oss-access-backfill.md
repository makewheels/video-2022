# M061 OSS 访问日志日期范围补采

## Java 真源

在 M060 基线 `74064c0b` 的 `server/video/src/main/java` 检索补采、同步、访问日志和 OSS 采集关键字，并核对 37 个控制器的 167 处映射。`FileController` 处理当次文件访问，`StatisticsController` 聚合已经写入的统计数据。Java 无对应 HTTP 入口，属新增能力。

`70cb3ac3` 退役了旧日志数据桶任务。其父提交的 `OssLogController` 曾提供 `GET /oss-log/generateOssAccessLog`，以查询字符串接收两个由 `LocalDate.parse` 解析的参数 `startDate` 和 `endDate`。它按闭区间逐日同步采集，成功返回 HTTP 200 空体，反向区间直接返回空体。绑定或解析失败，以及向外抛出的采集异常，由 `GlobalExceptionHandler` 返回 `code=1`、`message="未知错误"`、`data=null`，采集异常会结束循环。手动入口没有天数上限、滞后校验或 `force`，并发没有显式互斥。生产侧按日志文件 key 检查是否跳过，日志行按 MD5 检查重复。旧对象前缀采用北京时间日期。

M061 沿用逐日同步执行语义。当前新增入口使用任务指定的 POST 路径和 UTC 日期，整段校验通过后才进入 M060 单日采集。结果采用 Java `Result` 的 `code/message/data` 形状，按日汇总完成和失败状态。

## 实现与验收

- 通过 `build_backend_application(..., oss_access_backfill=True, oss_access_log_bucket=bucket, oss_access_log_prefix=prefix, oss_access_log_consumer=consume)` 在隔离后端装配入口，默认路由返回 404。通过 `oss_access_backfill_max_days` 设置区间上限，通过 `oss_access_log_lag_days` 设置滞后天数。
- 默认允许最多 31 个 UTC 自然日，滞后窗口继承 M060。校验使用包含两端的日期范围。
- 复用 M060 检查点。已完成日期的普通请求直接得到 `done`。显式 `force=true` 从头列举已完成日期，并在新一轮的首批检查点保存触发原因。
- 验证同步汇总、整段校验、重复请求、强制重跑、部分失败、并发检查点冲突、默认关闭和全量门禁。

强制重跑使用新的批次 ID，从首个 OSS 分页开始，旧批次记录继续保留。未完成的批次沿用 M060 的续跑与尝试次数限制。Mongo 按来源、日期、批次序号保证唯一，检查点更新使用版本比较。并发竞争导致当前请求失去检查点时，该日返回 `failed`，随后继续处理范围内的其他日期。

### 校验文案

以下为 M061 的新增响应定义。HTTP 状态为 200，`code=1`，`data=null`。

| 条件 | `message` |
|---|---|
| `startDate` 或 `endDate` 缺失或格式无效 | `<参数名> 必须为有效的 YYYY-MM-DD 日期` |
| 开始日期晚于结束日期 | `startDate 不能晚于 endDate` |
| 区间超过上限 | `日期范围不能超过 31 天`，数值随配置调整 |
| 含未满滞后窗口的日期 | `日期范围包含未满滞后窗口的 UTC 日期` |
| `force` 类型或值无效 | `force 必须为 true 或 false` |
| 请求体无法解析为 JSON 对象 | `请求体必须为 JSON 对象` |

## 交付验证

```bash
cd serverless
uv run --extra web --group deployment --with pytest --with pytest-asyncio python -m pytest tests -q
uv run --with ruff --no-project ruff check src tests
cd ..
uv run --no-project python scripts/check_file_length.py
```

| 门禁 | M061 | 同环境 M060 基线 `74064c0b` |
|---|---|---|
| 全量 pytest | 808 passed，14 failed，51 errors，1377 skipped | 793 passed，14 failed，51 errors，1377 skipped |
| 定向 pytest（M061、M060、架构边界） | 36 passed，其中 M061 15 项 | — |
| Ruff | 通过 | — |
| Python 文件长度 | 通过 | — |

共享 uv 缓存只读，验证使用系统临时目录中的缓存副本和虚拟环境。全量 pytest 的 65 个失败或错误用例在两次运行中逐项相同，均遇到本地回环监听的 `PermissionError`。本次环境未达到任务书的全量 858 passed、零失败门槛。
