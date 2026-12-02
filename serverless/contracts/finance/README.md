# M063 · OSS 访问费用黄金样本

[cases.json](cases.json) 保存合成的 FileAccessLog 片段、查询时的费用状态及固定期望。两个 profile 独立读取同一份快照。用户 a 拥有 red、blue 两个视频，b 拥有 green，c 没有访问。所有时间均带偏移，所有十进制量均用字符串保留原始 scale。

## 金额（人民币元）

| Java 真源 | 固定口径 |
|---|---|
| UnitPriceService.getOssAccessUnitPrice | JVM 本地小时 00:00 至 08:00 前每 GiB 0.25 元，08:00 起 0.50 元。除以 1024³ 后先保留小数点后 20 位，HALF_DOWN。 |
| OssAccessFeeService.create | unitName 写 GB，unitPrice 实为元/字节，amount 保留 size 的有符号字节数。feePrice = abs(setScale20(unitPrice × amount))。零字节得到 20 位零，负字节保留负数量、产生正费用。 |
| OssAccessFeeService.convertToBill | originChargePrice = abs(setScale20(各 feePrice 之和))。roundDownPrice = abs(setScale2(originChargePrice) − originChargePrice)。realChargePrice = setScale2(originChargePrice − roundDownPrice)。所有 setScale 都用 HALF_DOWN，恰好半单位时向零舍入。 |
| TransactionService.createTransaction | 应付保留两位元，0.01 元等于 1 分；钱包变动取应付的相反数。样本不执行扣款。 |

persistedFeeCases 直接从已存费用开始对照账单公式。0.005 元应付 0.00；0.006 元先算出差额 0.004，再对 0.002 舍入，应付也是 0.00；0.009 元应付 0.01。负的已存费用在求和后取绝对值，与负 size 在单笔阶段取绝对值的顺序不同。

## 账期、归属与补采

- FileAccessLogService.saveAccessLog 从视频取 ownerId 写入日志 userId，记录当时的 createTime。OssAccessFeeService.create 沿用日志 userId、id → accessId、createTime → billTime，videoId 和 fileId 来自调用参数。clientId、sessionId 不参与归属。
- CreateBillTask 每天本地午夜触发。EnvironmentService 精确匹配 dev 时选当天，其余 profile 选昨天。FeeRepository 以本地零点构造的左闭右开窗口查询 billTime，按 userId 和 CREATED 过滤。样本把 JVM 默认时区固定为 Asia/Shanghai；旧 Java 通过 Hutool 使用运行时区。profile 决定查询窗口，费用记录本身没有 profile 分组键。
- 同一用户的多个视频合成一张 OSS_ACCESS 账单。仅有零费用也有一张账单，没有匹配记录则跳过。accessIds 表示成员集合；实际 Java 通过费用的 billId 反向关联并把状态更新为 CHARGED。账单 chargeTime 取生成时刻。
- OSS 补采保存 OssAccessLog，单独采集该记录产生零笔访问费用。若使用已有 FileAccessLog 重算，价格与账期均取该记录原 createTime。例中 3 月 4 日处理的 late 仍属上海时间 3 月 1 日；若原账期已经跑过，日任务没有自动回扫。重新调用在线 saveAccessLog 会写入当前时间，不能用它模拟保留旧时间的重放。
- StatisticsRepository.aggregateTrafficData 对 fileAccessLog.createTime 用双闭区间过滤，Mongo 的日期格式化未指定时区，按 UTC 日汇总原始 size。样本 midnight 在报表属 3 月 1 日，在上海账期属 3 月 2 日。

契约测试仅在 tests 中读取样本，实体生成、调度、持久化和钱包交易留给后续任务。
