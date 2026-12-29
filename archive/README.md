# Java 兼容工程

2026-12-29 将原 `server/` 的 Maven 多模块工程整体移到 [java/](java/)。[video](java/video/) 仍为正式站打包网页和接口，[youtube](java/youtube/) 保存独立服务的源码和镜像配置。HTTP 调用关系和线上实例保持原样。新后端工作从 [Python 入口](../serverless/README.md) 开始。

## 从仓库根构建

使用 JDK 21，先用 `mvn -v` 确认 Maven 实际使用的 JDK。网页依赖由 pnpm 锁定。根 [Dockerfile](../Dockerfile) 使用仓库根作为上下文。

```sh
pnpm --dir web install --frozen-lockfile
pnpm --dir web run build
mvn -f archive/java/pom.xml -pl video -am -Pspringboot package -DskipTests
mvn -f archive/java/pom.xml -pl youtube -am package -DskipTests
```

网页输出在 `archive/java/video/src/main/resources/static/`，主站 JAR 位于 `archive/java/video/target/`。运行集成测试前，先将 Spring 测试配置指向专用 MongoDB 测试实例。部分测试会清空集合。不要把生产连接传给测试。

## 还原路径

归档前基线为 `baffa742`。从当前干净分支切出独立回退分支。先撤销本次文档整理提交以消除链接冲突，然后依次运行 `git revert 779b2f5e` 和 `git revert a473987c`。该顺序保留 Python 开发版本，恢复 CI、Docker、Vite、Java 样本定位和 Python 路由核查。若仅需完整恢复整理前的代码，可在独立工作区检出 `baffa742`。复测后再评估发布，master 的路径变更可能触发正式站部署。
