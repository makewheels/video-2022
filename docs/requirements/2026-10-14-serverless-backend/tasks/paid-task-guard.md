# M022 付费任务未知受理防重

| 已存在（文件 / 函数） | 本次新增 |
|---|---|
| `business/cloud_task_submission.py` 的 `prepare`、`dispatch` 以稳定 taskId 保存任务，并用 `CREATED → SUBMITTED` 认领发送。断连和 HTTP 5xx 留在 `SUBMITTED`，`recover` 到期直接失败。 | 在同一收件箱记录 `NOT_SENT → SENDING → ACCEPTED / UNKNOWN / FAILED`。重复调用返回 `IN_PROGRESS`。未知结果进入等待和核对。 |
| `business/cloud_task_callback.py` 的 `_claim` 比对当前 attempt 并原子认领旧 `fcTask` 回执。`CloudTaskSubmission.callback` 对新收件箱执行对应的 attempt 和产物路径校验。 | 新收件箱的有效回执可以确认未知受理，并与原回执认领原子写入。 |
| `business/task_recovery.py` 的 `RawTaskQueue` 提供原片命令租约和恢复。`business/task_deadlines.py` 的 M021 提供退避和死信出口。 | 付费任务沿原云任务扫描认领核对租约。确认不存在达到上限后，复用 M021 死信出口，并由原云任务扫描处理已有失败投影。 |
| `adapters/cloud_submit.py` 的 `FcHttpClient.submit` 每次只做一次 HTTP 交换。`adapters/mongo_cloud_tasks.py` 的 `MongoCloudTaskInbox.change` 提供活跃视频事务和 CAS。Python 的 MPS 提交已退役。 | Mongo CAS 增加受理版本条件。查询端口使用 provider、taskId 和 attemptId，调用方注入实现。 |

通过 `build_backend_application(..., paid_task_guard=True)` 与现有云任务组件一起显式启用。注入 `paid_task_lookup` 后可核对远端受理，由 `paid_task_check_interval` 和 `paid_task_max_checks` 控制间隔和核对预算，默认 30 秒、2 次。确认不存在时计入预算。查询无结论或省略查询时继续等待。当前 attempt 的有效回执也能确认受理。

对启用前的 `CREATED` 记录，首次认领先补写 `NOT_SENT`。启用前的 `SUBMITTED` 记录到期后进入核对。历史请求 ID 可能来自上一 attempt。已明确收到的 HTTP 429 继续沿用原有退避和次数上限。

## 验证

提交、回调、核对并发及 M021 相邻测试共 59 项通过。Ruff 和 Python 文件长度门禁通过。测试通过 fake 验证远端查询和付费提交次数。

全量门禁的默认缓存不可写，改用工作区已有的 Python 环境运行两次全量测试。同一沙箱内，基线 825 项通过，当前 848 项通过，均跳过 1377 项。本地 HTTP 和 MongoDB 测试所需的端口绑定被拒绝，导致两次运行中相同的 14 项失败和 51 项初始化错误。全量零失败门禁待可绑定本地端口的环境验收。
