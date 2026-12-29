# 迁移事实清单

2026-12-29，归档前基线 baffa742。对照 [现行架构](../../architecture/README.md)、[验收记录](03-环境隔离与小范围验收.md) 和 [历史计划](README.md)。

| 原描述或误解 | 核实结果 | 依据 |
|---|---|---|
| Java 已不需要 | 正式站仍把 web 打入 Java JAR，归档保留构建和部署 | [Dockerfile](../../../Dockerfile)、[CI](../../../.github/workflows/ci.yml) |
| YouTube 源码移走即可关服务 | 线上调用与仓库布局分开处理，未停远端实例 | [调用契约](../../../serverless/contracts/youtube/README.md) |
| Serverless 只有 FC 原型 | 腾讯云北京已有 SCF 函数，早期 FC 为历史方案 | [事件入口](../../../serverless/src/video_serverless/backend_scf.py) |
| 观看链接已覆盖所有接口 | /watch/* 与主 API 分属不同函数，原主函数仍只读 | [发布范围](../../deployment/README.md) |
| dev 桶等同独立测试环境 | 线上也使用该桶，需按账号、库、对象前缀隔离 | [环境核查](03-环境隔离与小范围验收.md) |
| 归档会丢失样本 | 432 个工程文件均迁移，417 个 Java 文件，测试相对路径随层级更新 | [兼容工程](../../../archive/README.md) |

复核命令在仓库根运行。

```sh
git ls-files 'archive/java/*.java' | wc -l
git grep -n 'archive/java' -- Dockerfile web/vite.config.ts .github/workflows
git grep -lE 'MongoClient|pymongo|bson' -- serverless/src archive/java/video/src
```

## 本次实际验证

Mac 上使用隔离的临时 MongoDB，开发机和线上数据库均未用于回归。JDK 21、Maven、TypeScript、Vite 和 Python 测试均在本地运行。

| 目标 | 结果 |
|---|---|
| Java 全模块 package | 776 项通过，无失败或跳过。video 和 youtube 均产出 JAR，主站 JAR 内含 BOOT-INF/classes/static/index.html |
| 网页 | tsc -b、Vite 构建通过，保留大文件告警 |
| Java 代码风格 | Maven checkstyle:check 通过 |
| Serverless | Python 3.12.12、3.13.11、3.15.3 分别运行，均为 3214 通过、5 跳过、1 警告。各版本 Ruff 通过 |
| 开发说明 | 3.15.3 的 ASGI 本地健康检查 200，观看、路由、调度共 23 项通过，脚本测试 6 项通过 |
| 未验证 | Mac 和 Windows 未找到 Docker 命令，未构建镜像。未触发远端 CI 或 Linux 生产包构建，未升级线上解释器 |
