# Video 2022 改造提案

2026-12-29 · 待确认，尚未执行。先读[迁移路线图](迁移路线图.md)和[现状核查](迁移事实清单.md)。本文件来自讨论记录，其余五份文档从 Mac 复制。Mac 工作分支为 archive-java-refresh-docs，Windows 当前分支的代码可能与文档不同。

## 范围与边界

本次规划覆盖文档重组、统一 Python 3.13、Serverless 代码入库、构建和发布。正式站 Java 业务继续运行，保留两个 Java 模块的构建和回退能力。Tablestore 见[独立方案](Tablestore迁移.md)，本次不建表、不迁库、不切正式站流量。禁止开启腾讯云 CLS，包括临时验证函数。

## 1. 文档重新设计

根 README 保留当前入口、快速开始和导航。docs/README.md 维护唯一文档地图。统一使用英文目录和中文文件名。

| 目录 | 内容及现有资料去向 |
|---|---|
| architecture | 服务、域名、依赖、数据与权限。合并 design 下仍有效的设计 |
| business | 将原业务目录整理成用户、上传、转码、观看、互动、计费等主题 |
| api | 按业务域维护接口契约，注明实际开放范围 |
| development | 本地环境、后端、前端、客户端和测试指南 |
| operations | 合并部署、配置、密钥、回滚、费用与排障说明 |
| plans | 合并 migration 和 requirements 中仍在推进的计划，区分 Serverless、Tablestore、Java 退役 |
| decisions | 保留有长期影响的技术选择、依据和取舍 |
| archive | 合并归档目录，保留 Java、早期 FC、已完成需求、验收记录和历史变更 |

先列出旧路径、目标路径、重复主题及引用方，再逐组迁移。同步代码和测试中读取文档的路径，包括 routes.md 和 audit.md。用脚本检查相对链接、大小写、锚点与文件清单。现行文档预计 40–60 份，不按数量强删资料。

更新 AGENT.md。一个事实只在一个地方维护，其他文档链接引用。待办和 AI 执行记录留在共享 task-queue，代码历史交给 Git，临时分析不进仓库。计划完成后提炼正式结论，再归档过程材料。

## 2. Python 3.13

北京 SCF 曾实测 Python3.13 返回 3.13.11。复核各项目的解释器、uv 锁文件、CI、Dockerfile、发布脚本与运行时。开发和构建优先对齐 3.13.11。逐项验证 CLI、AI Agent、测试、转码镜像与 Serverless。Linux 原生扩展按 3.13 重建，不沿用 3.12 二进制包。依赖按兼容性最小调整。

## 3. Serverless 正式化

先保存现网函数清单、版本、摘要、域名映射及可恢复包，不提交凭据。将 video-2022-watch 的业务装配和页面纳入可重复的仓库构建，核对 video-2022-backend 的预览边界。逐步整合上传和观看能力，保留[真实视频链接](https://serverless.oneclick.video/watch/?v=30JCPF)。先验证新入口，再单独确认移除合成演示和独立函数。测试与生产身份、数据库和对象前缀隔离。

所有新建 SCF 函数显式设置 AutoCreateClsTopic 和 AutoDeployClsTopicIndex 为字符串 FALSE。创建后及发布后回读 ClsLogsetId、ClsTopicId 均为空，核对未多出日志资源。

## 4. 验收与发布

1. 单独提交文档、版本和函数整合，核对与 Mac 分支的差异，保留回退点。
2. 跑 Python、Java、前端和脚本测试，核对实际通过、失败及跳过数量。验证 Linux 可重复构建和旧包恢复流程。
3. 批准后 push、创建 PR 并检查 CI。合并前核对 master 上的 Java 自动部署触发条件，避免误发。
4. 隔离验收上传、登记、签名、主子清单、OSS 分片、浏览器播放与拖动。发布后复查正式站、API 只读限制及费用开关。失败时恢复匹配的旧源码包、运行时和路由。

## AI 执行时间初估

盘点 0.5–1 小时，文档重组 2–4 小时，版本统一 1–2 小时，线上代码入库 1–2 小时，整合发布流程 2–4 小时，测试回滚 1–2 小时，发布验收 1–2 小时。合计 8.5–17 小时，CI 排队和云端等待另计。

## 执行状态（2026-12-29）

仓库侧改动（PR #331，分支 `docs-python313-serverless-formal`）：

- 文档重构：`docs/` 统一为 architecture、business、api、development、operations、plans、decisions、archive 八个英文目录和中文主题文件名；`docs/README.md` 为唯一文档地图；`scripts/check_docs_links.py` 检查相对链接、大小写与锚点并接入 CI。
- Python 3.13：`ai-agent`、`cli`、`test`、`serverless`、`transcode-worker` 的 `.python-version`、`requires-python`、`uv.lock`、CI/部署工作流、Dockerfile 与发布脚本统一对齐 3.13.11；`serverless/release/release_support.py` 构建目标改为 3.13.11；发布前校验函数 Runtime 与制品目标 Python 主版本一致。
- Serverless 正式化：从现网函数包核对后，`video-2022-watch` 的入口与页面资产入库为 `serverless/watch/`，新增 `watch` 构建 flavor（入口 `watch.main`，保留 `WATCH_CFG` 环境变量配置），纳入可重现构建、校验与隔离冒烟。新建 SCF 函数辅助方法显式写入 `AutoCreateClsTopic="FALSE"`、`AutoDeployClsTopicIndex="FALSE"` 并置空 Cls 字段。
- 未开启腾讯云 CLS；Tablestore 未动；Java 保持在线，`archive/java/` 构建与部署路径保留。

仍需云端权限或另行确认的事项：

- 线上 `video-2022-backend` 仍为 Python3.12 运行时且 `BACKEND_READ_ONLY_PREVIEW=true`、使用只读 Mongo 账号；切换运行时需要 `UpdateFunctionConfiguration` 权限（当前 CI 子用户策略不含），需与 3.13 制品一起由有权限账号执行并复验原生依赖、上传与播放后，再决定开放写路由。
- 2026-12-29 已删除 `video-2022-watch-demo` 和 `/demo/*`，真实观看函数继续运行。
- 现网函数可恢复包与版本清单需用腾讯云凭据导出保存（不提交凭据）。
