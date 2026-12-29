# M069 钱包交易可恢复协议（设计确认）

范围：把旧 `TransactionService.createTransaction` 的扣款序列改成“可重放不重复扣款”，为 M070 单次扣款、M071 失败恢复、M072 端到端验收提供协议。

## 旧实现与已证实的间隙

旧序列（`WalletService.changeBalance` + `TransactionService.createTransaction`）：

1. 按 userId 取钱包（不存在则创建）。
2. 读钱包 → `balance = balance - amount` → 整文档 save。
3. 再读钱包，把当前余额写进 Transaction。
4. `save(Transaction)`。
5. 对**整批** bill 写同一个 transactionId，再整批置 CHARGED。

M068 已逐点复现的间隙：

| 中断点 | 结果 |
|---|---|
| 步骤 2 后 | 已扣款、无流水、账单仍 CREATED |
| 步骤 4 后 | 有流水、账单无 transactionId |
| 步骤 5 之间 | transactionId 已写、状态未 CHARGED |
| 重放同一批 bill | 再次扣款；同一 `sourceId` 可产生多条流水 |
| 批量扣款 | 所有 bill 被关联到**最后一条**流水的 transactionId |

步骤 2 的读改写不是原子操作，并发扣款会丢更新。旧代码允许余额为负，本协议保持。

## 协议：意图 → 原子扣款标记 → 收尾

不假定 Mongo 副本集。只依赖单文档原子更新（`find_one_and_update` + 聚合更新管道，MongoDB 4.2+）。

### 1. 认领（claim）

向 `transaction` 插入一条 **PENDING** 消费流水：

```
{ userId, walletId, amount, transactionType: "CONSUMPTION", transactionFlow: "EXPENSE",
  transactionStatus: "PENDING", sourceId: <billId>, transactionTime, createTime, updateTime }
```

`sourceId` 上的**唯一部分索引**（`transactionType = CONSUMPTION`）保证同一 bill 只有一条流水；重复插入捕获 `DuplicateKeyError` 后读取已有流水继续。

### 2. 扣款（debit）

对钱包做一次原子更新，扣余额与写标记是同一次写：

```
filter: { _id: walletId, "pendingCharges.<billId>": { $exists: false } }
update: [ { $set: {
  balance: { $subtract: ["$balance", <amount>] },
  "pendingCharges.<billId>": { amount, balanceAfter: { $subtract: ["$balance", <amount>] }, createTime },
  updateTime
} } ]
```

- 匹配到 0 条：标记已存在，说明这笔已经扣过，直接读标记，**不再扣**。
- 不校验余额，保持旧行为允许负数。
- `pendingCharges` 是新增的可选 map 字段，旧代码忽略；正常路径在收尾时删除，只在在途窗口存在。

### 3. 收尾（finalize）

按顺序执行、全部幂等：

1. `transaction`：`PENDING → PAID`，写入 `balance = 标记.balanceAfter`。
2. `bill`：写 `transactionId = 流水 _id`、`billStatus = CHARGED`。
3. `wallet`：删除 `pendingCharges.<billId>`。

### 4. 恢复（recover）

- 扫 `transactionStatus = PENDING` 的消费流水：
  - 有标记：已扣款，直接收尾；
  - 无标记：未扣款，执行扣款后收尾。
- 已 `PAID` 但账单未 `CHARGED` 的流水：重新收尾（`charge` 重放同一 bill 也会走到这里）。
- 残留标记（流水已 PAID）：按标记清理；标记存在本身不会导致重复扣款。

## 字段与索引

| 位置 | 变更 | 兼容性 |
|---|---|---|
| `wallet.pendingCharges` | 新增可选 map，仅扣款窗口存在 | 旧读写忽略；无历史数据需要回填 |
| `transaction.transactionStatus` | 新增值 `PENDING`（原只有 `PAID`） | 仅在隔离实现写入；旧 Java 不会读这些新文档 |
| `transaction.sourceId` | 新增唯一部分索引 `{sourceId:1}`，`partialFilterExpression: {transactionType:"CONSUMPTION"}` | 建索引前需核对历史无重复 sourceId；失败则先人工归并 |
| `transaction.transactionStatus` | 新增普通索引 | 用于 PENDING 扫描 |
| `wallet.pendingCharges` | 新增稀疏索引（清理在途标记用） | 可选，不影响读写 |

不新增 Transaction 业务字段；`balance` 在 PENDING 阶段缺省，PAID 时补齐。

## 行为差异（需确认）

1. **批量关联**：新实现每张 bill 关联自己的流水，修正旧实现“整批指向最后一条流水”的行为。历史数据不重写。
2. **钱包创建**：保留“不存在则创建”。账号登录时已创建钱包，扣款路径正常不会新建；并发下的唯一性仍依赖登录链路，未在本协议扩大。
3. **余额负数**：保留旧行为，不因余额不足拒绝扣款。

## 回退

- 代码默认不装配到生产入口；`enabled` 开关关闭即回到旧实现。
- 新索引可删除；`pendingCharges` 字段无需回填、可忽略。
- 不修改任何历史账单/流水文档。

## 验收

- 隔离 Mongo：重复 `charge`、每个崩溃点后 `recover`、并发 `debit` 均只扣一次；余额与流水 amount/balance 一致；每张 bill 关联自己的流水。
- 真实账期样本与生产拓扑仍归 M072/M001，不在本设计内宣称通过。