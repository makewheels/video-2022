# 计划索引

2026-12-29 核对。当前生产流量仍由 Java（`oneclick.video`）承载，Python/SCF 在 `serverless.oneclick.video` 推进正式化，MongoDB 是现用数据库。正在推进的计划如下：

| 计划 | 当前状态 | 文档 |
|---|---|---|
| OSS 兼容协议 | 分支验证中，生产未切换 | [S3 交接与验收](OSS改用S3协议-交接.md) · [初始方案](OSS改用S3协议.md) |
| Serverless 正式化 | 观看页源码与 `watch` flavor 已入库并可重现构建/冒烟；Python 3.13.11 统一完成仓库侧改动。主后端云端运行时仍为 Python3.12、线上仍只读预览，切换待有云端权限的账号执行 | [文档重构与 Python 升级及 Serverless 正式化](文档重构与Python升级及Serverless正式化.md) · [环境隔离与验收](环境隔离与验收.md) · [历史实施台账](serverless-backend/progress.md) |
| Tablestore 迁移 | 仅方案与工程量评估，未开通、未建表、未迁数据 | [Tablestore 迁移](Tablestore迁移.md) |
| Java 退役 | 源码已归档到 `archive/java/` 并保留构建，正式站在线；退役另排 | [迁移路线图](迁移路线图.md) · [迁移事实清单](迁移事实清单.md) |

其它材料：

- [迁移路线图](迁移路线图.md)：分阶段总计划与当前边界。
- [迁移事实清单](迁移事实清单.md)：已核实的说法与依据。
- [整理与验收](整理与验收.md)：第一阶段实施说明。
- [文档重构与 Python 升级及 Serverless 正式化](文档重构与Python升级及Serverless正式化.md)：当前执行计划（文档重构、Python 3.13、Serverless 正式化、测试与发布）。
- [serverless-backend/](serverless-backend/)：2026-10-14 起 Python 后端迁移的详细记录与路由盘点（`overview/routes.md`、`overview/audit.md`）。
- 已完成需求与历史记录见 [需求归档](../archive/requirements/README.md)。
