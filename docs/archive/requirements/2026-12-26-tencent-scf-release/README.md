# 腾讯云 SCF 发布回退与只读预览签名（2026-12-26）

- [需求](requirements.md)
- [实施计划](plan.md)
- [验证记录](verification.md)

关联当前设计：[serverless-backend.md](../../early-fc/Serverless后端候选设计.md)。

状态：**已完成**（代码、离线测试与流水线就绪；CI 专用 CAM 子用户 `video-2022` 与 Infisical `video-2022-secrets` prod `/tencent-scf` 已就绪，`deploy-scf.yml` 真实跑通 run `51924678834`；云端验收见[验收记录](../../../plans/serverless-backend/deployment/tencent-scf-2026-12-26.md)）。
