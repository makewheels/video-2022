# OSS 改用 S3 兼容协议交接

更新于 2026-12-29，北京时间。分支 `feat-oss-s3-protocol`，基线 `master@0c21c7fb`。本分支只交付代码与验证记录，尚未合并、部署或切换协议。生产继续使用原生 OSS 和 `video-2022-prod`，开发测试保留 `video-2022-dev`。不迁移对象、MongoDB 或 Tablestore，不下线 Java，不启用腾讯云 CLS。

## 从哪里继续

首要阻塞是阿里云 STS。Mac 当前 CLI 身份调用北京 AssumeRole 返回 NoPermission。使用已有授权的开发环境上传身份和限定测试前缀做端到端验收，禁止用生产凭据代替。凭据从 Infisical 的 video-2022-secrets 开发环境读取，禁止提交临时令牌、签名 URL 或配置导出。

1. 先在 dev 验证 STS 小文件、分片上传、HEAD、预签名 GET、下载内容比对和删除。验证异常中止能清理分片。复测浏览器 CORS、Android 真机与旧客户端，确认上传完成通知、MongoDB 登记和 HLS 播放。验收后按本次 key 清理。
2. 处理发布包不可覆盖约束。当前 cloud_transport 先 HEAD、再 PUT、最后回读，存在并发覆盖窗口。未验证原子保护前不要用于正式发布。核实 GetBucketVersioning 权限，不要直接扩大生产 RAM 权限。
3. 旧 PoC 验证了 virtual-hosted、SigV4、multipart、ACL 和 CORS。IfNoneMatch 不支持，STANDARD_IA 被忽略。IA 逻辑本次保留，切换前决定停用或另行处理，不能据请求成功就认定已降级。
4. 建 PR 跑 Linux 打包、全链路 CI、浏览器和 API 集成测试。发布前核对 watch 与 backend 独立包、运行时和预览限制，禁用自动创建 CLS 主题及索引。合并可能触发正式部署，需另行确认。
5. 回退时恢复旧客户端与服务包、原生 OSS 配置。桶、对象 key 和业务数据不动。实验入口清理独立于本分支，不随版本回退恢复。

## 实现范围

- Python 后端和 watch 使用 S3Bucket，发布工具、functions、转码 worker、CLI、AI Agent 使用 boto3。Java video 和 youtube 使用 AWS SDK v2，STS 仍用阿里云。
- Web 使用 AWS JS SDK，移除会被 SDK 拒绝的 512 KiB 分片设置。Android 使用 AWS Android SDK，指定 cn-beijing 签名区域并恢复进度回调。
- 保持旧 STS 响应中的 endpoint。新客户端将 oss-cn-beijing.aliyuncs.com 转为 https://s3.oss-cn-beijing.aliyuncs.com，使用虚拟主机访问。保留现有 OSS_ENDPOINT 配置，避免旧客户端直接收到 S3 地址。
- 参见[初始方案](OSS改用S3协议.md)和[当前架构](../architecture/README.md)。

## 实测记录

| 范围 | 本次结果 |
|---|---|
| Serverless | Mac 临时快照、Python 3.13.11、独立 MongoDB，3203 通过、5 跳过、1 条弃用警告。Ruff 通过。Windows 不具备符号链接权限，打包用例已修正路径、换行及 DLL 释放问题。 |
| Web | 74 项通过，tsc、lint、Vite 构建通过，存在大包警告。Node 26 运行 Vitest 使用 NODE_OPTIONS=--no-experimental-webstorage。测试经过 SDK 构造，但未发出真实上传。 |
| Android | Windows 无可用 SDK，改在 Mac Android 35、JDK 21 执行 testDebugUnitTest 成功。未真机上传。 |
| CLI、AI Agent、转码 worker | 分别通过 139、178、26 项。AI Agent 使用临时本机 MongoDB。 |
| functions | Mac 22 项通过。Windows 首轮 fMP4 路径问题导致 2 项失败，将 FFmpeg HLS 路径转为正斜杠后，Windows 和 Mac 全量复测均为 22 项通过。 |
| Java | Windows 全量 775 项中 2 项失败。修正本地转码测试模拟的 S3 异常，连同限流和 OSS 测试复跑 25 项通过。并发限流首轮出现 63 次超过 60 次限制，未修改限流实现。最终在 Mac 使用 JDK 21 和独立 MongoDB 全量复测 775 项全部通过，youtube 测试编译成功（提示 springboot profile 未激活）。 |

## 本次云端清理

已删除合成样片函数 video-2022-watch-demo 和 /demo/*，保留 /watch/* 与 /*。检查时 video-2022-watch、video-2022-backend 均为 Active，[真实观看页](https://serverless.oneclick.video/watch/?v=30JCPF) 返回 HTTP 200。本次未重跑完整播放。未删除测试库或视频对象。

另已删除无近期调用的 SpeakUp 冷启动实验函数 speakup-code312。正式域名仍指向 speakup。清理前近 14 天监控显示正式函数调用 266 次、错误 266 次，直连 /api/health 返回 HTTP 446 context deadline exceeded。此故障需在 SpeakUp 项目独立排查，未修改其正式服务。
