# M080 异常查询与日志兼容

M080 的验收项见原始台账。以 `ExceptionController`、`GlobalExceptionHandler`、`RequestLogInterceptor`、
`StartupService` 和 `MongoConfiguration` 为准。

| 项目 | Serverless 行为 |
| --- | --- |
| 异常查询方法与身份 | Spring MVC 实际选择不限定方法的 `@RequestMapping("getById")`。`GET`、`POST`、`PUT`、`PATCH`、`DELETE` 与 `HEAD` 均执行查询，`OPTIONS` 走共享路由处理。公开入口保留可选 token 解析。 |
| 参数与选择条件 | `exceptionLogId` 必填，缺失沿用 HTTP 200、`code=1` 并写异常日志。空值按空字符串查。重复值由逗号连接，保留空格，支持 `exceptionLogId[]` 作为回退和 UTF-8 URL 编码表单。JSON 正文不参加绑定。24 位十六进制查 BSON ObjectId，其余查 BSON 字符串。 |
| 查询结果 | 命中返回 `id`、`systemErrorCode`、`systemErrorMessage`、`exceptionMessage`、`exceptionStackTrace`、`createTime`。未命中返回 `code=0`、`data=null`。Java 仅有单条 ID 查询，多余筛选和分页参数不参与查询。 |
| 时间与空值 | Mongo 时间字段写 BSON Date，毫秒精度。异常查询 JSON 返回 UTC 毫秒时间，如 `2024-01-02T03:04:05.678Z`。异常记录缺少 `createTime` 时复现 Java 构造时的当前时间，显式 BSON null 原样返回为 JSON null。其余可空字段落库省略、读取时出现在 JSON 中。 |
| 普通请求日志 | 复用同步 `requestLog` 写入。保留 `requestPath`、原始路径与查询串、请求头首值、连接对端 IP、`response.httpStatus`、BSON Date 的 `startTime` 与 `endTime`、BSON Int64 的毫秒差 `timeCost`。请求和响应正文、响应头未采集，字段省略。 |
| 日志边界 | 原 `/file/access`、`/heartbeat/add` 仍跳过普通请求日志，两处的异常处理仍可写 `exceptionLog`。身份前置拒绝不写请求日志。请求日志写失败保留原业务响应，业务不重放。 |
| 启动日志 | 运维方显式调用 `MongoStartupJournal.save` 时，可写入原 `startupLog` 集合，保留自动 ObjectId、BSON Date 的 `createTime` 及五个嵌套对象 `hostInfo`、`jvmInfo`、`osInfo`、`runtimeInfo`、`userInfo`。三张日志集合的写入均省略 `_class`。 |

## 未迁移的旧行为

- Java 在根 Spring Context 刷新时同步采集 JVM、主机、系统、运行时和用户信息。FC 装配和冷启动不自动采集或写入。仓库内未发现读取 `startupLog` 或将 `requestLog` 作为业务输入的消费者，外部报表和运维脚本未核验。
- Java 的 `ThreadLocal` 请求日志上下文、写入中断后可能残留的上下文，以及 Java 异常类名和堆栈格式留在旧运行时。Python 用请求局部值及本运行时堆栈表达同一字段。
- 查询保留正常查询串和 URL 编码表单。Servlet multipart 绑定及容器层 TRACE 行为未接入。本次也未改变共享请求日志的凭据处理策略，原接口已有的专用管理密钥处理仍由原接口负责。

## 验证

使用 Spring 7.0.5 MVC 和 Spring Data MongoDB 5.0.3 对原控制器核对路由、绑定和 BSON 查询类型，再用
Python HTTP 测试覆盖返回字段、过滤和分页参数边界。实际 BSON 字段用独立的本机 MongoDB 核对。
