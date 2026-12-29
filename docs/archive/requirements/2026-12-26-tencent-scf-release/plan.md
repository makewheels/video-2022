# 实施计划

状态：执行中

## 设计决策

- **纯标准库 TC3-HMAC-SHA256 客户端**（`serverless/deploy/tencent_scf_api.py`）：与 `check_reproducible.py` 一致用 `python -B` 运行，无需在发布机上安装阿里云/腾讯云 SDK；网络异常统一封装为不含原始 URL 的 `ScfApiError`。
- **固定函数与地域**（`serverless/deploy/tencent_scf_release.py`）：函数固定 `video-2022-backend`、地域 `ap-beijing`，冒烟域名强制 HTTPS 且拒绝 `oneclick.video`/`www.oneclick.video`。
- **回退语义**：SCF `Event` 函数的自定义域名与 HTTP 触发器指向 `$LATEST`，因此回退通过把发布前下载的真实 ZIP 字节重新 `UpdateFunctionCode` 到 `$LATEST` 实现，并用远端重新下载的 SHA256 校验一致。`configure-preview` 失败时回退发布前完整环境变量（内存持有，不写日志）。
- **大包 COS 中转**：官方 `UpdateFunctionCode` 的 `ZipFile` Base64 上限为 20M（实测当前产物 10.37 MB，编码约 13.8 MB，走内联）；`tencent_scf_api.py` 在 Base64 超过 19 MB 时改用私有空桶 `video-2022-code-1253319037`（命名遵循 `<slug>-code-<APPID>`，1 天生命周期兜底，Active 后立即删对象）。
- **预览封面签名**：`V2_PREVIEW_COVER_OSS_SIGNING` 缺省 `false` 保持原有 `PublicCoverUrls`；为 `true` 时要求已有 `OSS_BUCKET`/`OSS_ENDPOINT`/`OSS_ACCESS_KEY_ID`/`OSS_ACCESS_KEY_SECRET` 齐全并复用 `SignedUrls`（`slash_safe=True`、7200 秒、强制 `https`），此模式不要求 `V2_PREVIEW_COVER_BASE_URL`。

## 文件变更

- 新增 `serverless/deploy/tencent_scf_api.py`、`serverless/deploy/tencent_scf_release.py`。
- 新增测试 `serverless/tests/test_tencent_scf_api.py`、`serverless/tests/test_tencent_scf_release.py`、`serverless/tests/test_scf_preview_cover_sign.py`。
- 修改 `serverless/src/video_serverless/backend_runtime.py`（`_preview_cover_urls` / `_validate_preview_origin`）。
- 新增 `.github/workflows/deploy-scf.yml`；修改 `.github/workflows/deploy.yml` 的 `paths-ignore`。
- CI 取密约定：Infisical 项目 `video-2022-secrets`、环境 `prod`、路径 `/tencent-scf`，注入 `TENCENTCLOUD_SECRET_ID` 与 `TENCENTCLOUD_SECRET_KEY`（使用控制台创建的专用最小权限 CAM 子用户）。

## 阶段

1. 合并流水线、预览封面签名与文档（PR，CI 全绿，确认不触发 Java `deploy.yml`）。
2. 创建 Mongo 自定义只读角色 `video2022PreviewRead` 与用户 `video2022_preview`（仅 `find` 于 `video`/`cover`/`user`），凭据存 Infisical。
3. 用发布工具部署 master SCF 制品，再用 `configure-preview --apply-preview-config` 开启只读预览与 OSS 封面签名，做真实云端验收。
