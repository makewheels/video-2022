# 文档地图

从 [项目入口](../README.md) 确认使用的站点。本页是唯一的文档地图，其余目录只在各自 README 维护索引。

| 目录 | 内容 | 入口 |
|---|---|---|
| [architecture](architecture/README.md) | 服务、域名、依赖、数据与权限，以及仍在使用的专题设计 | [架构与数据](architecture/README.md) |
| [business](business/README.md) | 业务规则，按用户、上传、转码、观看、互动、计费等主题整理 | [业务索引](business/README.md) |
| [api](api/README.md) | 按业务域维护的接口契约与实际开放范围 | [接口索引](api/README.md) |
| [development](development/README.md) | 本地环境、后端、前端、客户端和测试指南 | [开发与测试](development/README.md) |
| [operations](operations/README.md) | 部署、配置、密钥、回滚、费用开关与排障 | [发布与回滚](operations/README.md) |
| [plans](plans/README.md) | 仍在推进的计划：Serverless 正式化、Tablestore、Java 退役 | [计划索引](plans/README.md) |
| [decisions](decisions/README.md) | 有长期影响的技术选择、依据和取舍 | [决策记录](decisions/README.md) |
| [archive](archive/README.md) | 历史资料：Java 归档、早期 FC、已完成需求、验收记录、历史变更 | [历史材料](archive/README.md) |

[变更日志](CHANGELOG.md) 只记录已交付时间线。

约定：一个事实只在上述一个位置维护，其他文档链接引用；按日期归档的验收记录只描述当时版本，后续结论写入新的记录或计划。新计划放 `plans/`，完成后提炼正式结论到 `architecture/` 或 `decisions/`，过程材料移入 `archive/`。
