# v2 与 Java 并存交接

## 入口与开关

- 集成发布脚本 `deploy/execute_backend_release.py` 仍指向 dev 函数和 dev OSS 桶。backend 包走 `video_serverless.backend_fc.handler` → `backend_runtime.get_runtime` → `build_from_env` → `build_backend_application` → `viewing.watch_logs`。P1 的 `fc_handler.handler` 没有这条链路。
- 发布可显式设 `PUBLIC_BASE_URL=https://v2.oneclick.video`，同时用于播放、封面前缀和回调。未指定时沿用 FC 触发器地址。拒绝旧站基址和旧站 Host。发布固定 `BACKEND_HTTP_ONLY=true`，阻断直接恢复、扫描和计时事件。手工装配不能仅靠关闭 ENABLE_TASK_EVENTS 防止 recover。
- 默认不注册观看日志。先确认 v2 客户端每次访问仅向一个后端发一次 GET `/watchController/addWatchLog`，再选择 `ENABLE_WATCH_LOG=true`。另需 `ENABLE_FEISHU_WATCH_NOTIFY=true` 和完整的 `VIDEO_FEISHU_APP_ID`、`VIDEO_FEISHU_APP_SECRET`、`VIDEO_FEISHU_CHAT_ID` 才发送。关闭通知开关可保留观看记录。不要输出环境、正文或响应。

## 行为与边界

观看指打开页面。请求和视频均为 READY 才通知。按 videoId、sessionId、状态查已有日志，FC 对 READY 访问复用确定性 ObjectId 防并发重复。先插日志再取自增后次数，计数失败可能留下日志，重放不补发。Java 不使用相同的确定性 ID，同时打两端仍有竞态。缺失 sessionId 会合并访问。地区只读 ip_cache。通知在返回前同步发送，单次套接字超时 1 秒，无线程、重试或补偿。群内可见 IP 和 UA，仅限授权群。

## 切流前仍需核验

1. 核对实际 ZIP、Python 3.12 冷启动、FC 版本与触发器、v2 TLS 和访问日志，确认无定时器、自动迁移或默认数据写入。现有 dev 触发器匿名 GET/POST，需核对公开写路由及限流。发布每次重新生成播放签名密钥，需先处理旧播放链接失效问题。
2. 核实共享 Mongo 权限、事务、ID 分配和真实并发去重。确认 OSS 桶、封面路径、HLS、回调与前端请求均归 v2。创建和文件上传依赖尚未传入，_on_ready 仍会抛错。公开列表冒烟不能证明完整业务可用。
3. 核对流水线可选变量传递和群权限。用独立会话验证一条日志、一次计数、一张卡，重放、分片和失败不追加，飞书不可达时观看仍成功。全程保持旧站配置不变。
