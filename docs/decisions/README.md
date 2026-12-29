# 决策记录

保留有长期影响的技术选择、依据和取舍。当前事实与设计细节链到 [架构](../architecture/README.md)、[发布](../operations/README.md) 和 [计划](../plans/README.md)。

| 编号 | 决策 |
|---|---|
| [0001](0001-Java归档与在线边界.md) | Java 多模块源码归档到 `archive/java/`，正式站继续在线 |
| [0002](0002-Python后端与腾讯云SCF.md) | 迁移后端采用 Python + 腾讯云 SCF + MongoDB + OSS |
| [0003](0003-自建云函数转码.md) | 媒体处理走自建 CPU/GPU 云函数而不是 MPS |
| [0004](0004-SCF发布回退与CLS禁用.md) | SCF 发布保留旧包和版本，禁用 CLS 自动开通 |
| [0005](0005-MongoDB保留与Tablestore评估.md) | 现用 MongoDB，Tablestore 另行评估迁移 |
