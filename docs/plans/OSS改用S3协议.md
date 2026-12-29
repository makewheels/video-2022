# OSS 操作改用 S3 兼容协议计划

2026-12-29 · 初始方案存档。已按全链路范围实施分支改造，以下盘点和问题保留为决策背景。最新状态见[交接与验收](OSS改用S3协议-交接.md)。

## 目标与非目标

- 目标：把视频对象存储的读写、签名、转码产物上传等操作，从阿里云 OSS 原生协议/SDK 改为 **S3 兼容协议**（AWS SigV4），继续使用现有桶（生产 `video-2022-prod`、开发测试 `video-2022-dev`），不迁移对象、不改 key 布局、不改 MongoDB。
- 非目标：不迁桶、不迁库；不动 Tablestore；不开启腾讯云 CLS；Java 不下线。

## 现状盘点（各组件当前协议与能力）

| 组件 | 当前 SDK / 协议 | 使用方式与关键能力 |
|---|---|---|
| `serverless/` Python 后端 | `oss2==2.18.4`（OSS 原生协议） | 9 个 OSS 适配器：`get_object`、`head_object`、`object_exists`、`delete_object`、`put_object_acl("public-read")`、`list_objects_v2`、`sign_url(GET, slash_safe=True)`；`backend_runtime.SignedUrls` 生成播放/封面签名 URL；`OssAvatars` 用纯标准库实现 OSS V1 签名 + STS AssumeRole |
| `serverless/watch/watch.py` | `oss2` | 生成封面/分片 GET 签名 URL、限定前缀 |
| `functions/cpu`、`functions/gpu`、`transcode-worker` | `oss2` | `resumable_download`、`put_object_from_file`、`put_object`、`object_exists`、`head_object`（读原片、传 HLS/封面/结果、回写） |
| `cli/`、`ai-agent/` | `oss2`（`StsAuth`） | 客户端用服务端下发的 STS 临时凭证直传：`resumable_upload`、`put_object_from_file` |
| `archive/java` 正式站 | `aliyun-sdk-oss`（`OSSClientBuilder`） | STS AssumeRole 下发上传凭证、`generatePresignedUrl`、`getObject`、`doesObjectExist`、`listObjectsV2`、`deleteObject`、`setObjectAcl`、`changeObjectStorageClass`、`copyObject`、`downloadFile`；`youtube` 模块另有 `AliyunOssService` |
| `web/` | `ali-oss` 浏览器 SDK | STS 临时凭证 + `multipartUpload`（视频、头像） |
| `android/` | 阿里云 Android OSS SDK | STS + `PutObjectRequest`（头像上传，`UploadWorker.kt`） |
| `ios/` | 无 OSS 直连 | 上传功能尚未实现 |

## 关键前提与兼容性核对（阶段 0 必须实测）

阿里云 OSS 提供 S3 兼容 API；按官方文档，S3 兼容 endpoint 形如 `https://s3.oss-cn-beijing.aliyuncs.com`（公网）和 `https://s3.oss-cn-beijing-internal.aliyuncs.com`（内网），鉴权为 RAM AccessKey + AWS Signature V4，SDK 中单独指定 bucket。官方兼容说明同时提示 ACL、存储类型、请求风格等存在差异，**以下能力必须先在 `video-2022-dev` 隔离前缀用独立临时对象实测，不能凭文档假设**：

- Endpoint / region（`cn-beijing`）/ 路径风格（path-style 与 virtual-hosted）与 HTTPS 证书。
- 鉴权：RAM 长期 AK、STS 临时凭证（`accessKeyId` + `secretKey` + `sessionToken`）。
- 读：`GET`/`HEAD`/`Range`（HLS 分片 206）、`ListObjectsV2` 分页、`CopyObject`、对象 ACL（`public-read` 是否生效，或是否必须改用 bucket policy/签名 URL）。
- 写：`PutObject`、multipart upload（分片大小、ETag、完成/中止、并发与重试）、`DeleteObject`、`AbortMultipartUpload`。
- 签名 URL：presigned GET 的有效期、参数格式（`X-Amz-*`）、带斜杠 key 的编码行为、浏览器/视频播放器（HLS 主/子清单与分片）是否兼容。
- 存储类型：`StorageClass` 变更（IA 逻辑是否保留待确认）在 S3 协议下是否可用。
- 浏览器直传：CORS 预检对 S3 endpoint 是否生效；STS 临时凭证在 S3 协议下是否可用。
- 错误码与头字段映射（`NoSuchKey`、403/404、缺少 `x-oss-*` 头对现有判断逻辑的影响）。
- 包体积与启动耗时：`boto3`/`botocore` 等 S3 SDK 进入 SCF 制品后的 ZIP 大小是否超过 19 MB 内联阈值、冷启动影响；超限时改用轻量 SigV4 实现或依赖裁剪。
- 费用：S3 兼容 endpoint 的流量与请求计费口径是否与原生协议一致。

参考文档：

- [OSS 与 Amazon S3 兼容的 API 及差异](https://www.alibabacloud.com/help/zh/oss/developer-reference/compatibility-with-amazon-s3)
- [使用 AWS SDK 访问 OSS](https://www.alibabacloud.com/help/en/oss/developer-reference/use-aws-sdks-to-access-oss)
- [从 Amazon S3 迁移数据到 OSS](https://www.alibabacloud.com/help/zh/oss/developer-reference/migrate-data-from-amazon-s3-to-alibaba-cloud-oss-1)

## 目标设计

1. **协议开关与配置**
   - 新增 `STORAGE_PROTOCOL=oss|s3`（默认 `oss`，便于灰度与回退）、`S3_ENDPOINT`、`S3_REGION=cn-beijing`、`S3_FORCE_PATH_STYLE=true`；原 OSS 配置保留。
   - 启动/装配时校验协议所需配置完整，缺失直接失败，不静默回退到另一种协议。
2. **Python 服务端（优先）**
   - 在现有 `ports/` + `adapters/` 分层内新增 S3 适配器，覆盖当前使用的全部最小操作（见盘点），与 `oss2` 实现并存；`backend_runtime.SignedUrls`、`watch.py` 按协议生成 GET 签名 URL。
   - 适配器契约测试对两套实现跑同一组用例；离线测试不访问真实桶。
3. **Python 工具与媒体函数**
   - `functions/cpu|gpu`、`transcode-worker`、`cli`、`ai-agent` 逐个替换 `oss2` 调用，保留 `STORAGE_PROTOCOL` 回退开关。
   - `OssAvatars` 的 OSS V1 签名与 STS RPC 同步改为 S3 SigV4；STS 签发 API 本身不换（仍是阿里云 STS）。
4. **Java 正式站（是否需要本次同步待确认）**
   - `BaseOssService` 已集中大多数调用，可抽象为 OSS/S3 两实现；`generatePresignedUrl`、`getObject`、`exists`、`list`、`delete`、`setAcl`、存储类型、复制逐项覆盖；STS 签发保留，仅切 endpoint/协议。
5. **端侧直传（建议二期，待确认）**
   - Web `ali-oss`、Android OSS SDK、CLI/AI Agent 的 `StsAuth` 改为 S3 SDK + STS + S3 endpoint；服务端上传凭证响应需保持向后兼容并标明协议/endpoint/region。
   - 若暂不做端侧，服务端签名 URL 仍会被浏览器/播放器直接消费，需在阶段 0 验证兼容。

## 分阶段实施与验收

| 阶段 | 内容 | 验收证据 | 回退 | 预计 |
|---|---|---|---|---|
| 0 | 兼容性 PoC：dev 桶隔离前缀逐项实测上面的核对清单；评估 SDK 包体积 | 兼容性矩阵、读写/签名 URL/HLS/CORS 实测记录，临时对象清理 | 不动生产 | 0.5–1h |
| 1 | serverless 适配层 + watch 增加 S3 实现与协议开关，契约测试 | 离线双协议测试通过；隔离函数验证 healthz/公开列表/封面签名/HLS | 切回 `STORAGE_PROTOCOL=oss` | 2–4h |
| 2 | 转码 worker、CPU/GPU 函数、CLI、AI Agent 切 S3 | 原片下载、HLS/封面上传、CLI/AI 上传与转码回调实测；镜像重建 | 回退镜像/开关 | 2–3h |
| 3 | Java 正式站（若纳入范围） | 签名 URL、封面、上传凭证、播放与转码回调验证 | 配置开关回退 | 3–5h |
| 4 | 端侧 Web/Android（若纳入范围） | 浏览器/真机直传实测；旧客户端兼容 | 保留旧 SDK 版本 | 3–5h |
| 5 | 观察期后清理旧实现与配置，补决策记录与文档 | 全链路验证通过、无回退需求 | — | — |

## 风险

- OSS 的 S3 兼容与原生 API 不等价：ACL、存储类型、错误码、presigned URL 参数与 multipart 细节的差异必须靠阶段 0 实测确认。
- SDK 依赖体积：`boto3`/`botocore` 进入 SCF 会显著增大 ZIP，可能触发中转桶或超出限制；需先量测，必要时用标准库 SigV4 或轻量库。
- 签名 URL 变化影响播放器、浏览器缓存与历史链接；旧链接（OSS V1 签名）在有效期内仍由 OSS 原生协议处理，不影响切换。
- 双协议期间配置错配（协议/endpoint/凭证）会造成 403/NoSuchKey，需启动校验。
- 现有上传角色 `role-oss-video-2022` 的跨桶权限缺口（仓库 `TODO.md`）与协议切换独立，但切换时需一并核对 RAM 权限。
- 未确认 S3 兼容 endpoint 的流量/请求计费与原生协议是否一致。

## 需要确认的事项

1. 范围：是否按推荐“先服务端（serverless + watch + 转码函数/worker + CLI/AI Agent + Java），Web/Android 端侧直传暂保留 OSS SDK 二期再定”？还是全链路一次切？
2. 动机：只切换到阿里云 OSS 的 S3 兼容端点，还是同时要支持任意 S3 兼容存储（决定抽象层与 endpoint 可配置程度）？
3. Java 正式站是否本次同步改，还是等退役/仅 Python 先切？
4. 是否接受 presigned URL 改为 S3 SigV4 形态（`X-Amz-*` 参数）？
5. 是否保留双协议开关灰度并可回退？
6. Python 侧是否接受新增 `boto3` 依赖（需先实测 SCF 包体积），否则改用轻量 SigV4 实现。
