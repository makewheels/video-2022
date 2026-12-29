# 0002 Python 后端与腾讯云 SCF

- 日期：2026-10-14 起；2026-12-29 更新
- 状态：生效

## 决策

新后端在 `serverless/` 用 Python 开发，部署到腾讯云北京 SCF（Event 函数，入口 `index.main_handler`，自定义域名 `https://serverless.oneclick.video`），继续使用 MongoDB 和阿里云 OSS。分层为 `business/`、`ports/`、`adapters/` 与装配入口 `backend_runtime.py`；业务规则不直接依赖云 SDK 或数据库驱动。

## 依据

- 原 Java 业务可以通过 HTTP 事件映射、持久化任务收件箱和条件更新保持兼容，不依赖常驻服务器。
- 早期 FC 原型方案与兼容约束保留在 [早期 FC 设计](../archive/early-fc/Serverless后端候选设计.md)。
- Python 版本与依赖按 SCF 实际支持的运行时对齐，当前统一目标见 [发布与回滚](../operations/README.md)。

## 影响

- 所有新建 SCF 函数必须显式关闭 CLS 自动建主题与索引，见 [0004](0004-SCF发布回退与CLS禁用.md)。
- 路由与业务装配范围以 `backend_runtime.py` 和 [routes.md](../plans/serverless-backend/overview/routes.md) 为准；未装配的路径不代理到 Java。
- 迁移计划与剩余工作见 [Serverless 正式化](../plans/文档重构与Python升级及Serverless正式化.md)。
