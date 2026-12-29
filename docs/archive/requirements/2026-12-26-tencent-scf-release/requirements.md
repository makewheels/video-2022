# 需求：腾讯云 SCF 可重复发布/回退与只读预览封面签名

## 背景

- 迁移目标已由用户确认为腾讯云北京 SCF 函数 `video-2022-backend`（Event，`index.main_handler`），自定义域名 `https://serverless.oneclick.video`；不用 `v2` 子域、不用阿里云 FC 承载新后端。
- 函数代码停留在 2026-12-18，落后于 master 多个兼容 PR；`BACKEND_READ_ONLY_PREVIEW` 未开启，线上以读写 Mongo 账号运行非预览模式。
- 仓库现有 `deployment_service.py`、`execute_backend_release.py` 等发布链路只面向阿里云 FC；`scf-package.yml` 只构建并上传制品，不发布到腾讯云 SCF。
- 私有 OSS 桶 `video-2022-dev` 下，非预览与 Java 使用 `SignedUrls` 签名 URL；原只读预览 `PublicCoverUrls` 只拼接未签名地址，在私有桶上会返回 403。

## 目标

1. 提供纯标准库的腾讯云 SCF 发布、回退与只读预览配置工具，支持 GitHub Actions（`uv run --no-project`）和本地受控环境运行。
2. 发布前拒绝带 CLS 计费日志主题/日志集配置的函数；保留发布前不可变版本快照与旧 ZIP 备份；发布后校验远端 `$LATEST` ZIP SHA256 并做 HTTP 冒烟；失败时自动恢复旧 ZIP 并复测。
3. 提供手动触发（`workflow_dispatch`）且仅限 `master` 完整 CI 通过提交的 `deploy-scf.yml`；修改它本身绝不能触发 Java 线上部署。
4. 只读预览支持可选 `V2_PREVIEW_COVER_OSS_SIGNING=true`，用函数已有 OSS 配置生成 7200 秒 `https` 签名封面 URL，同时保持默认未签名 `V2_PREVIEW_COVER_BASE_URL` 行为向后兼容。

## 非目标与红线

- 不切换 `oneclick.video` / `www.oneclick.video` 域名或流量，不停止、不修改、不退役 Java 服务及其源码。
- 不在发布流程中开启 SCF CLS 日志、预留并发、固定 IP 或任何新增付费资源。
- 不通过 API 自动创建腾讯云 CAM 子用户（避免风控短信/账号锁定）；不把主账号 AK 写入 GitHub Secrets 或 CI 取密路径。
- 回执、日志与错误消息不输出 Mongo URI、OSS AK/SK、腾讯云 SecretKey 或带签名的临时 URL。
