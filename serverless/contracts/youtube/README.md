# M073 香港 YouTube HTTP 契约

依据本仓库的 [香港控制器与服务](../../../archive/java/youtube/src/main/java/com/github/makewheels/video2022/youtube/) 和 [国内调用方](../../../archive/java/video/src/main/java/com/github/makewheels/video2022/video/service/YoutubeService.java)。[黄金样本](cases.json) 使用虚构数据，每行用例记录 HTTP 方法、编码后的路径、调用参数、响应状态和原始正文。时间、标识符、视频元数据和框架错误正文均为示例。

## 地址与版本

国内服务读取 `youtube-service-url`。[基础配置](../../../archive/java/video/src/main/resources/application.properties) 允许用 `YOUTUBE_SERVICE_URL` 覆盖默认香港 FC 地址，[生产 profile](../../../archive/java/video/src/main/resources/application-prod.properties) 直接指定 `https://video-youtube-video-hongkong-iabsngmqbv.cn-hongkong.fcapp.run`。国内调用方将业务路径直接拼到这个地址。只有旧代理健康路径含有 `2016-08-15` 和 `LATEST`。仓库 Dockerfile 打包 `youtube-0.0.1-SNAPSHOT.jar`，服务端口为 5037。线上实际镜像摘要、版本及健康状态未实测。

## 请求和正常响应

| 方法与路径 | 输入 | Java 正常返回（HTTP 200） |
| --- | --- | --- |
| GET `/youtube/getFileExtension` | 必传查询串 `youtubeVideoId` | JSON 对象，`extension` 是 yt-dlp 输出的字符串。国内调用方当前直接返回 `webm`。 |
| GET `/youtube/getVideoInfo` | 同上 | Google Videos.list 的第一项，保留原始字段，包括 `snippet`、`contentDetails`、`statistics`。创建 Google 客户端失败或捕获查询 IOException 时，方法返回 null，HTTP 正文为空。 |
| POST `/youtube/transferVideo` | JSON 对象，共用字段及 `youtubeVideoId`、`videoId`、`watchId` | 回显 `missionId`、`videoId`、`fileId`、`youtubeVideoId`，并返回 `message`「我是海外服务器，已收到搬运YouTube任务」。服务端未读取 watchId，国内调用方仍发送。 |
| POST `/youtube/transferFile` | JSON 对象，共用字段及 `downloadUrl` | 回显 `missionId`、`fileId`，并返回 `message`「我是海外服务器，已收到下载文件任务」。 |
| GET `/healthCheck` | 无 | 纯文本 `healthCheck2-yyyy-MM-dd HH:mm:ss`，服务端本地时间。 |
| GET `/2016-08-15/proxy/video-2022-hongkong.LATEST/video-2022-youtube/healthCheck` | 无 | 同一时间格式，前缀为 `healthCheck1-`。 |

两个 POST 的共用字符串字段是 `missionId`、`fileId`、`key`（对象键）、`provider` 以及三个 URL。Java 先访问 `getUploadCredentialsUrl` 获取凭证，对 ALIYUN 前缀执行上传，然后依次访问 `fileUploadFinishCallbackUrl` 和 `businessUploadFinishCallbackUrl`。调用方提供完整 URL，包括查询参数。

国内服务提交两个 POST 时设置 `X-Fc-Invocation-Type: Async`。FC 可返回 202 和空正文，此时只确认受理。表中的 JSON 来自 Java 同步方法，生成于下载、上传、回调和清理流程返回之后。适配器保留这两种响应的区别。

## 错误与适配边界

香港控制器没有自定义业务错误码或统一结果包装。Spring MVC 对缺少必传查询参数、缺少或无法解析的 JSON 请求体通常返回 400，对错误方法返回 405，对不支持的请求媒体类型返回 415。POST 使用 JSONObject，没有逐字段必填校验。空视频列表取首项、下载文件缺失或未捕获的服务异常可产生 500。框架或网关决定错误正文，不能依赖其中的固定字段。

显式构造 `YoutubeHttpClient(base_url, timeout=...)` 即可通过 `YoutubeService` 端口调用。客户端保留 HTTP 状态码与原始正文字节，包括非 2xx，不跟随重定向，不重试搬运请求。连接、超时等没有 HTTP 响应的错误由标准库抛出。默认运行时未装配此端口。替身只监听本机回环地址。长任务执行、临时盘容量、清理和线上回调验收留给 M074。
