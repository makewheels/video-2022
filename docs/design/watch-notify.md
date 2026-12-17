网页打开时调用 addWatchLog。Java 服务复用观看日志的时间、IP、区域和 UA，取 MongoDB 自增后的次数。保存成功后异步调用飞书自建应用鉴权和消息接口。仅使用纯文本，限制字段长度。队列满、超时或发送失败时允许丢失，不重试。群成员可见 IP 和 UA，仅授权人员加入。

## 生产接入

网页 `WatchPage.tsx` 加载观看信息和详情后调用 `/watchController/addWatchLog`，代表打开页面，不要求播放到首帧。Dockerfile 打包 server/video，生产 deploy.yml 经 Compose 运行该镜像。生产沿用 dev profile，按环境变量启用。沿用 videoId、sessionId 和状态的现有去重检查，并发查重和写入不具备事务保证。

在生产流水线已有的 Infisical 生产配置中注入 `VIDEO_FEISHU_APP_ID`、`VIDEO_FEISHU_APP_SECRET`、`VIDEO_FEISHU_CHAT_ID`。使用自建应用，启用机器人及以应用身份发消息权限，发布后邀请到专属群，使用该群 chat_id。流水线白名单和 Compose 传入同名变量，缺任一项即跳过。每次发送向飞书换取 tenant_access_token，仅在消息请求的 Authorization 头使用。连接超时 1 秒，每个请求限 2 秒，单线程最多排队 64 条。

上线通过 GitHub Actions。用新会话打开 READY 视频，核对群里一张卡及次数，重放同一请求并播放分片确认不追加。移除配置后重建容器可停用。
