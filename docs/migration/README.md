# 后端迁移状态

2026-12-29 核对。生产流量仍由 Java 承载，MongoDB 是现用数据库。

| 工作 | 当前证据 | 下一步 |
|---|---|---|
| Java 代码归档 | [两个模块完整迁入 archive/java](../../archive/README.md)，保留生产构建 | 独立评审切流与退役 |
| Python 视频链路 | [真实短片](https://serverless.oneclick.video/watch/?v=30JCPF) 经独立函数上传及播放，详见[验收记录](../requirements/2026-12-28-migration-roadmap/03-环境隔离与小范围验收.md) | 将独立装配纳入可重复发布流程，验收完整上传网页 |
| 主后端预览 | 独立 SCF API 保持只读 | 验证写入、回调、权限、移动端、YouTube 和回退 |
| Python 版本 | 开发使用 3.15.3，SCF 仍用 3.12 | [云端升级条件](../deployment/README.md) |
| Tablestore | [现有方案及 AI 执行时间估算](../requirements/2026-12-28-migration-roadmap/02-Tablestore.md) | 先做集合与查询盘点、本地契约试点，尚未建表或迁移生产数据 |

[原始路线图](../requirements/2026-12-28-migration-roadmap/README.md) · [迁移事实清单](../requirements/2026-12-28-migration-roadmap/facts.md) · [历史实施台账](../requirements/2026-10-14-serverless-backend/progress.md)。台账中 110/127 是当次记录，不能用于判断今天是否可以下线 Java。
