# M021 deadline、有限重试和失败出口

| 已存在（文件/函数） | 本次新增 |
|---|---|
| `business/task_recovery.py` 的 `submit`、`dispatch`、`consume` 已写入 deadline 并用持久租约认领。`recover` 通过 `MongoTaskInbox.due` 查询到期活跃行，有限量，无匹配时无写入。既有 `max_deliveries` 限制投递次数，`recover_task` 对超时的 `PROCESSING` 直接置为 `DEAD`，缺少恢复状态、失败计数、重试退避及人工重投。 | 开关启用时，到期或已知执行错误通过原有租约 CAS 一次写入状态与 `attempts`。历史活跃行的缺失计数按 0 处理。未耗尽预算时进入 `RETRY_PENDING`，按失败次数线性退避。到达重试时间后复用原投递与消费。 |
| `business/cloud_task_callback.py` 的 `recover`、`_defer`、`_expire` 已按 deadline 处理媒体回执、失败延期和历史兜底。无匹配时不写库。遗留转码过期可直接置 `DEAD`，回执处理延期没有通用尝试预算或人工重投。 | M021 的记录、预算和人工操作作用于 `rawCompletionInbox`。云媒体继续使用独立的回执与提交恢复路径。 |
| `business/task_events.py` 的 `handle_event`、`_run` 已接收目标唤醒与定时恢复，区分过期租约和待消费投递。无匹配时无任务写入。默认 Mongo 事件适配器的 `limit` 是游标批次大小，到期扫描没有总量上限。入口本身无重试或人工重投策略。 | 同时启用 M019 和 M021 时，事件恢复接入同一个有总量上限的到期查询和重试策略。目标恢复事件也能处理过期的 `PROCESSING` 和到达重试时间的任务。 |

## 开启与重投

- 默认关闭。显式传入 `build_backend_application(..., task_deadlines=True)`。FC 运行时等价配置为 `ENABLE_TASK_DEADLINES=true`。
- 默认第 3 次超时或已知失败进入 `DEAD`，`deadLetter` 保存最后一次错误、attemptId 和失败时间。退避间隔依次为 1 分钟和 2 分钟。
- 使用私有事件 `{"action":"requeue","taskId":"raw-completion-<videoId>","reason":"已修正输入"}`。重投记录原因与上一份死信，清零计数并换用新的 attemptId。随后通过既有恢复入口投递到期任务。
- 到期查询使用 `deadline <= now`、可恢复状态和总量上限。没有匹配行时返回空结果且发起零次写操作。既有的定时或事件唤醒仍负责触发查询。
