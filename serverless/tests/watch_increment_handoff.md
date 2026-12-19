# SCF 观看计数故障诊断

在 serverless 下，使用全新、无认证、仅回环监听的 standalone Mongo，显式设置 MONGODB_URI 指向该实例。沿用 isolated_database 的随机库和清理逻辑。先创建 fixture，再由 entry 替换环境。执行以下命令，检查 double 和 mongo 两组输出及跳过数。

```sh
uv run --offline --no-sync python -m pytest -v -s tests/diagnose_scf_watch_increment.py tests/test_*watch*.py
uv run --offline --no-sync ruff check .
```

2026-12-20 宿主复验 `922a23e4`：新建临时目录并核对回环 standalone mongod 的 PID 后，显式运行诊断与 `tests/test_*watch*.py`，93 通过、无跳过。真实本地 Mongo 和替身均复现下表，飞书仅为替身。写前失败重试虽返回成功却漏计，写后丢响应则计数保留，两个故障均未通知；尚未修复。故障发生在驱动调用边界，模拟更新前抛错或更新返回后丢弃结果。每次重试重建 SCF 运行时，保留存储。下表为两次请求的累计观测，非兼容契约。诊断通过只表示注入和安全检查通过，仍需检查 UNDERCOUNT 和卡片数。

|场景|业务码|事件|计数|飞书 POST / 卡片|
|---|---|---|---|---|
|正常|0 → 0|1|1 → 1|2 / 1|
|写前失败|1 → 0|1|0 → 0|0 / 0|
|写后丢响应|1 → 0|1|1 → 1|0 / 0|

Java WatchService 按 videoId、sessionId、请求状态查重，请求 READY 先加计数再存实际状态，双 READY 才通知。SCF WatchLogs.record 只在双 READY 先用稳定 _id 抢占。两种故障均留下相同去重依据，重试在 duplicate 返回。总数也无法证明某一次访问是否已计入。恢复 Java 顺序会重新引入并发重复计数风险。

最小候选方案是仅在双 READY 且写入方统一时，用同一 Mongo 会话事务提交抢占和增量。先确认部署支持事务，另用隔离副本集验证回滚、未知提交结果及并发。冲突后核验同一事件，未知提交按事务协议处理，不能直接重做增量。历史残缺记录不能自动补计。standalone 无法验证事务。

若必须支持 standalone，可参考 WalletCharges 的意图、原子标记和幂等收尾。在视频文档内按事件条件更新，将标记与增量原子写入，再完成事件。需设计新字段、并发重放及标记保留策略。单独在日志上标 pending 仍有写后丢响应窗口。

飞书保留提交确认后的尽力通知，禁止在可重试事务体内发送。未知提交或进程退出仍可能漏发。若要求可靠投递，另评估持久化发件箱及发送去重。
