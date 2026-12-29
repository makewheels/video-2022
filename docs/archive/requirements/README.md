# 需求归档索引

已完成或已收尾的需求按建档日期目录保存在此，正文保持原样。仍在推进的计划移到 [计划索引](../../plans/README.md)，不再在此新增目录。

| 需求 | 状态 | 入口 |
|---|---|---|
| GPU 云函数自建转码 | CPU/GPU 链路已发布并有云端验收；真实素材/移动 HDR 及部分故障矩阵待验 | [2026-10-07-gpu-cloudfunction-transcode](2026-10-07-gpu-cloudfunction-transcode/README.md) |
| 腾讯云 SCF 发布与只读预览 | 已完成（代码、离线测试与流水线就绪） | [2026-12-26-tencent-scf-release](2026-12-26-tencent-scf-release/README.md) |
| 视频观看通知 | 已完成 | [2026-12-16-watch-notify](2026-12-16-watch-notify/README.md) |
| 评测数据改为可读 JSON | 已合并（PR #108） | [2026-08-12-video-agent-evaluation-json](2026-08-12-video-agent-evaluation-json/) |
| Video Agent 评测与 Langfuse | v1 已完成，生产回流待接入 | [2026-08-12-video-agent-evaluation](2026-08-12-video-agent-evaluation/) |
| 项目文件结构审计与重组 | 审计与重组完成，待人工复核（PR #109） | [2026-08-12-project-structure-review](2026-08-12-project-structure-review/) |
| Langfuse 项目隔离 | 已完成（PR #110） | [2026-08-13-video-langfuse-project-isolation](2026-08-13-video-langfuse-project-isolation/) |

## 历史目录约定

需求目录使用 `YYYY-MM-DD-<feature>`，日期表示需求建档日，不随后续实施或验收日期变化。存量月级目录按首次引入 Git 的提交日期补齐日，正文历史日期保持原样。

当前仍在推进的需求与计划统一放在 [docs/plans/](../../plans/README.md)；完成后提炼正式结论到架构或决策记录，过程材料归档到本目录。
