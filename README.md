# Video 2022

视频上传、转码与播放平台。新后端在 [serverless/](serverless/README.md) 开发，使用 Python、腾讯云 SCF、MongoDB 和阿里云 OSS。正式站继续运行 [Java 兼容工程](archive/README.md)。

| 入口 | 当前范围 |
|---|---|
| [观看南极光](https://serverless.oneclick.video/watch/?v=30JCPF) | 独立 SCF 观看页，单条视频，只读，使用隔离库 |
| [SCF 健康检查](https://serverless.oneclick.video/healthz) | 后端只读预览。健康检查不验证媒体或数据库 |
| [正式站](https://oneclick.video/) | Java 提供网页和业务 API，继续承载用户流量 |

## 快速开始

在仓库根执行。需要 uv。以下检查无需生产凭据，不上传文件。

```sh
uv run --isolated --locked --project serverless --extra web --group deployment python -B -m pytest -p no:cacheprovider -q serverless/tests/test_scf_playback.py
```

[启动与测试](docs/development/README.md) · [发布与回滚](docs/deployment/README.md) · [迁移进度](docs/migration/README.md) · [文档地图](docs/README.md)

## 目录

| 目录 | 用途 |
|---|---|
| [serverless](serverless/README.md) | Python 服务、契约测试、打包和发布 |
| [web](web/) · [console](console/) | 观看与上传前端、开发者控制台 |
| [functions](functions/) · [transcode-worker](transcode-worker/) | 媒体函数与转码工作进程 |
| [cli](cli/README.md) · [ai-agent](ai-agent/) | 命令行上传和视频助手 |
| [android](android/) · [ios](ios/) | 移动端客户端 |
| [archive/java](archive/README.md) | 正式站 Java 与独立 YouTube 工程，保留构建和恢复能力 |

## API 接口文档

[接口目录](docs/api/)记录兼容行为。[SCF 路由清单](docs/requirements/2026-10-14-serverless-backend/overview/routes.md)用于迁移比对。是否对外开放以具体函数装配及验收记录为准。

## 业务文档

[架构和请求链路](docs/architecture/README.md) · [业务流程](docs/1-关键设计.md) · [贡献指南](CONTRIBUTING.md) · [变更记录](docs/CHANGELOG.md)

## License

MIT
