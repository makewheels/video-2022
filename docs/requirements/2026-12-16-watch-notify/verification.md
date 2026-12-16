# 本地验证

在 server 目录用 JDK 21 运行。以下命令包含本机只读 Maven 缓存和禁止动态挂载代理时使用的参数。

```sh
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
mvn -o -pl video -Dcheckstyle.skip=true \
  -Daether.syncContext.named.factory=rwlock-local -Daether.syncContext.named.nameMapper=static \
  -DargLine="-javaagent:$HOME/.m2/repository/net/bytebuddy/byte-buddy-agent/1.17.7/byte-buddy-agent-1.17.7.jar" \
  -Dtest=WatchNotificationTest,FeishuWatchNotifierTest -Dwatch.preview=true test
```

6 项通过。覆盖保存成功后通知、重复跳过、入队异常、保存失败、字段和时间、敏感内容、缺配置、模拟鉴权及消息业务错误。预览调用生产方法 `FeishuWatchNotifier.buildCard(String title, int count, WatchLog event)`，只打印示例 JSON。单独预览用 `-Dtest=FeishuWatchNotifierTest#preview`。

替换为 `-Dtest=WatchServiceTest,FeishuWatchNotifierTest` 运行集成测试。当前沙箱拒绝连接 localhost:27017，WatchServiceTest 21 项在上下文初始化时报错，需在可访问测试 MongoDB 的环境复跑。未调用真实飞书，未部署。
