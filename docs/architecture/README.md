# 请求链路与数据边界

## 正式站

浏览器访问 oneclick.video。根 [Dockerfile](../../Dockerfile) 构建 web，复制静态产物到 archive/java/video，随后由 Maven 将页面和 Spring Boot 业务代码打入同一个 JAR。正式站镜像仍需 Java 21。[Compose 配置](../../docker-compose.yml) 和 [发布流程](../../.github/workflows/deploy.yml) 继续维护。移动源码没有改变线上路由。

## Serverless

| 域名 serverless.oneclick.video 下的路径 | 腾讯云北京函数 | 数据和用途 |
|---|---|---|
| /watch/* | video-2022-watch | 独立视频观看页。MongoDB 读取观看信息、档位和分片元数据，签名后 302 跳转 OSS |
| /demo/* | video-2022-watch-demo | 合成视频验证页，仅排查播放器问题 |
| 其他路径 | video-2022-backend | [SCF 入口](../../serverless/src/video_serverless/backend_scf.py) 解析事件，[装配入口](../../serverless/src/video_serverless/backend_runtime.py) 决定可用路由，线上保持只读预览 |

观看和演示页分别使用独立函数包，当前源码发布流程只更新主后端。真实视频的观看页已跑通，不能据此推断所有路由已经对外提供。完整网页上传、云端回调、移动端及历史记录仍需各自验收。

## 存储

MongoDB 保存业务数据。视频和 HLS 对象留在 OSS。线上也使用名为 video-2022-dev 的桶，不能仅按名称判断测试隔离。测试使用独立库、专用身份和限定前缀。Tablestore 尚未替换现有数据库。[隔离及验收证据](../requirements/2026-12-28-migration-roadmap/03-环境隔离与小范围验收.md)

## 代码导航

从 [业务规则](../../serverless/src/video_serverless/business/) 查语义，从 [接口](../../serverless/src/video_serverless/ports/) 查契约，从 [适配器](../../serverless/src/video_serverless/adapters/) 查外部依赖。涉及 Java 兼容行为时对照 [原业务设计](../1-关键设计.md) 和 [契约样本](../../serverless/contracts/)。
