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

归档前基线为 `baffa742`。在独立分支用 `git log --oneline -- archive/java/pom.xml` 找到归档提交，使用 `git revert <提交号>` 恢复整个路径变更，包含 CI、Docker、Vite、Java 契约样本定位和 Python 路由核查。保留本地未跟踪文件，遇到路径冲突先备份。重新执行 Maven、前端和路由测试。合并到 master 可能触发正式站发布，勿将路径回退当作生产切换。
