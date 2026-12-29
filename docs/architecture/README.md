# 请求链路与数据边界

## 正式站

浏览器访问 oneclick.video。根 [Dockerfile](../../Dockerfile) 构建 web，复制静态产物到 archive/java/video，随后由 Maven 将页面和 Spring Boot 业务代码打入同一个 JAR。正式站镜像仍需 Java 21。[Compose 配置](../../docker-compose.yml) 和 [发布流程](../../.github/workflows/deploy.yml) 继续维护。移动源码没有改变线上路由。

## Serverless

| 域名 serverless.oneclick.video 下的路径 | 腾讯云北京函数 | 数据和用途 |
|---|---|---|
| /watch/* | video-2022-watch | 独立视频观看页。页面与播放入口源码在 `serverless/watch/`，纳入仓库可重现构建（`--flavor watch`）。MongoDB 读取观看信息、档位和分片元数据，签名后 302 跳转 OSS。 |
| 其他路径 | video-2022-backend | [SCF 入口](../../serverless/src/video_serverless/backend_scf.py) 解析事件，[装配入口](../../serverless/src/video_serverless/backend_runtime.py) 决定可用路由；读/写路由由环境变量组装，当前线上函数仍由 `BACKEND_READ_ONLY_PREVIEW` 限制为只读预览，写路由开关默认关闭 |

观看页与主后端是独立函数包，主后端发布不会刷新观看页。`BACKEND_READ_ONLY_PREVIEW=false` 时会装配完整后端（写路由由 `ENABLE_*` 开关控制），需要与主后端匹配的 Python 运行时、MongoDB 身份与对象前缀；测试与生产身份、数据库和对象前缀隔离。[隔离及验收证据](../plans/环境隔离与验收.md)。

## 存储

[S3 兼容协议分支](../plans/OSS改用S3协议-交接.md)沿用原桶、对象键和 STS 凭证响应。新版客户端将北京 OSS 主机转换为 s3.oss-cn-beijing.aliyuncs.com，以虚拟主机模式和 cn-beijing 区域签名。生产仍使用原生 OSS。

MongoDB 保存业务数据。视频和 HLS 对象留在阿里云 OSS：生产使用 `video-2022-prod`（`ALIYUN_OSS_VIDEO_BUCKET` / `ALIYUN_OSS_VIDEO_ACCESS_BASE_URL` 与 prod 身份凭据），`video-2022-dev` 保留给本地开发、测试和隔离验收。测试使用独立库、专用身份和限定前缀。Tablestore 尚未替换现有数据库。

## 专题设计

- [关键设计](关键设计.md)：Java 兼容实现的系统总览与业务流程。
- [自建云函数点播处理设计](云函数转码设计.md) · [GPU 转码 Worker 设计](GPU转码Worker设计.md)
- [Video Agent 评测体系](VideoAgent评测设计.md)
- [网页观看通知](观看通知.md)

## 代码导航

从 [业务规则](../../serverless/src/video_serverless/business/) 查语义，从 [接口](../../serverless/src/video_serverless/ports/) 查契约，从 [适配器](../../serverless/src/video_serverless/adapters/) 查外部依赖。涉及 Java 兼容行为时对照 [关键设计](关键设计.md) 和 [契约样本](../../serverless/contracts/)。
