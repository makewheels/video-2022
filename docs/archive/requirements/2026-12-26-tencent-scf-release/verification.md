# 验证记录

状态：执行中

## 离线验证（PR 阶段）

- 新增单测覆盖：TC3-HMAC-SHA256 签名独立重算、腾讯云错误脱敏（错误消息中含 SecretKey 字符串也不会外泄）、传输异常不含 URL；`UpdateFunctionCode` Base64 与大小上限、`UpdateFunctionConfiguration` 排序变量与空 CLS、`PublishVersion`、`wait_active` 状态/ModTime 轮询与超时。
- 发布编排测试：清单 commit/SHA256/size/入口与 `index.py` 校验、CLS 开启时拒绝改动、发布成功备份与回执无密（注入 `OSS-SECRET-SENTINEL` / `PASS-SENTINEL` 断言不出现在回执）、冒烟失败自动回退旧 ZIP 并复测、远端 SHA 不一致回退、回退包哈希不符拒绝、预览配置 dry-run/apply/失败恢复环境、CLI 异常只输出异常类型名。
- 预览 OSS 签名端到端测试（`backend_scf.main_handler`）：默认模式仍输出 `https://covers.invalid/...` 未签名地址；开启 `V2_PREVIEW_COVER_OSS_SIGNING=true` 后用真实 `oss2` 离线签名生成 `https://video-2022-dev.oss-cn-beijing.aliyuncs.com/...%20...?OSSAccessKeyId=...&Signature=...` 且保留 `_PREVIEW_FIELDS` 投影；非法开关值或缺任一 OSS 键在连接 Mongo 前抛错。
- 工作流守护测试：断言 `deploy.yml` `paths-ignore` 同时包含 `serverless/**` 与 `.github/workflows/deploy-scf.yml`，`deploy-scf.yml` 仅 `workflow_dispatch` 且限 `master`。
- 本地门禁结果（合并前提交记录后补 exact commit）：serverless 全量 `1789 passed, 1391 skipped, 0 failed`；`ruff check serverless`（line-length 120）通过；`scripts/check_file_length.py` 通过；工作流 YAML 解析与全部 `run` 脚本 `bash -n` 通过。

## 云端准备已完成（本 PR 之前的只读/隔离配置）

- SCF `video-2022-backend` 已解绑并删除独占 CLS topic/logset（全地域 topics=0、logsets=0，`ClsLogsetId`/`ClsTopicId` 为空，`IgnoreSysLog=true`）。
- DNS CNAME `serverless` → `1253319037.ap-beijing.tencentscf.com`；Let's Encrypt 证书 `dRDfo8sb`（有效期至 2027-03-26）绑定 SCF 自定义域名；`tls-cert-manager` 已支持跨主域续期并实测覆盖 `serverless.oneclick.video`。`oneclick.video` 与 `www.oneclick.video` A 记录未变。
- 开启预览前实测：未开启预览时 `GET /healthz` 200、`GET /video/getPublicVideoList?skip=0&limit=1` 200 `code:0`（封面已带 OSS 签名），`GET /healthCheck` 为后端 404（符合非预览装配）。

## 待补充（合并后部署与开启预览后）

- 真实 `tencent_scf_release.py --mode deploy` 部署回执（远端 SHA256 比对、发布版本号、冒烟状态码）。
- 只读 Mongo 用户角色 `rolesInfo` 证据与 `configure-preview --apply-preview-config` 回执。
- 开启预览后的 `/healthCheck`、`/healthz`、公开列表 `code:0`、签名封面实际 HTTP 200 拉取、写入 403、遗留 Host 421、Java `/healthCheck` 正常证据。
