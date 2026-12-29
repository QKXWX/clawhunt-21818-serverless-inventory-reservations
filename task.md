# 任务：将库存预占 Serverless 函数重构迁移为幂等、可重试、并发安全的处理器

## 背景

`workspace/inventory` 中的 `handler` 是早期快速上线的遗留实现：它在一次同步调用里完成 JSON 解析、字段校验、库存扣减、预占登记和响应拼装，库存与预占保存在模块级全局字典中，且完全没有使用同目录下已经提供的 `inventory.store`。上线后暴露出以下问题：

1. **重复投递重复生效**：Serverless 平台通常至少投递一次。同一个 `event_id` 在批次内重复、或整批重试时，遗留实现会再次扣减库存、再次释放预占，没有幂等判重。
2. **并发超卖**：遗留实现先读库存再写库存（check-then-act），两个并发调用争抢最后一个单位时可能都读到“有货”，最终把库存扣成负数。
3. **坏记录中断整批**：任意一条记录 JSON 非法、缺字段、数量非法或库存不足，都会抛异常中断整个批次，后续有效记录无法处理，也不返回 SQS 风格的 `batchItemFailures`。
4. **释放语义不明确**：释放不存在的预占会抛异常；重复释放已释放的预占会再次把数量加回库存，造成库存虚增。
5. **难以测试**：状态与依赖耦合在模块全局变量里，无法注入存储，无法稳定回归测试。

你的任务是在**不改变公开输入输出契约**的前提下，将遗留实现重构迁移为一个幂等、可重试、并发安全、可测试的 Serverless 库存预占处理器，并补齐回归测试。

## 公开入口与依赖注入

`inventory` 包必须导出（`from inventory import handler` 与 `from inventory.handler import handler` 均可用）：

```python
def handler(event: dict, context: object | None = None) -> dict: ...
```

- `event`：SQS 风格批次事件，见“输入契约”。
- `context`：可选对象。若 `context` 带有不为 `None` 的 `store` 属性，**必须使用该 store** 完成所有库存、预占与幂等读写；否则使用包内默认内存 store（同一进程内跨调用保持状态）。
- handler 不得在模块内另建一份库存/预占账本或幂等集合；所有状态都必须通过 store 的四个方法读写。不得假设 store 的具体类型，只依赖下文协议（verifier 会注入自己的实现）。

## 库存 store 协议

store 必须提供以下四个方法，且每个方法相对于并发调用是原子的（verifier 会注入线程安全实现）：

```python
class Store:
    def reserve(self, event_id: str, reservation_id: str, sku: str, quantity: int) -> str: ...
    def release(self, event_id: str, reservation_id: str) -> str: ...
    def get_stock(self, sku: str) -> int | None: ...
    def get_reservation(self, reservation_id: str) -> dict | None: ...
```

### reserve(event_id, reservation_id, sku, quantity) -> str

尝试创建一个新预占。**检查顺序固定为：event_id → reservation_id → sku → 库存**。返回值只能是：

| 返回值 | 含义 | 状态修改 / 是否占用 event_id |
|---|---|---|
| `"reserved"` | 新预占成功 | 库存 `-= quantity`；预占登记为 `active`；记录 event_id |
| `"duplicate"` | event_id 已在此 store 生效过（先于其他检查） | 不修改；event_id 早已占用 |
| `"conflict"` | reservation_id 已存在（无论 active 还是 released） | 不修改；不占用 event_id |
| `"unknown_sku"` | sku 不在库存表中 | 不修改；不占用 event_id |
| `"insufficient_stock"` | 当前库存 `< quantity` | 不修改；不占用 event_id |

### release(event_id, reservation_id) -> str

尝试释放一个预占。**检查顺序固定为：event_id → 预占是否存在 → 预占状态**。返回值只能是：

| 返回值 | 含义 | 状态修改 / 是否占用 event_id |
|---|---|---|
| `"released"` | 释放成功 | 预占状态变为 `released`；库存 `+=` 该预占的 quantity；记录 event_id |
| `"duplicate"` | event_id 已在此 store 生效过（先于其他检查） | 不修改；event_id 早已占用 |
| `"not_found"` | reservation_id 不存在 | 不修改；不占用 event_id |
| `"already_released"` | 预占已处于 released 状态 | 不修改；不占用 event_id |

### get_stock(sku) -> int | None

返回当前库存；sku 不在库存表中返回 `None`。

### get_reservation(reservation_id) -> dict | None

返回预占当前状态的**副本**：`{"sku": str, "quantity": int, "status": "active" | "released"}`；不存在返回 `None`。

### 原子性与失败语义

- 每个方法内部必须把“检查 + 修改”作为同一个原子操作完成，不得被并发调用交错；`reserve`/`release` 不得超卖，库存不得为负。
- 返回业务失败状态（`conflict`、`unknown_sku`、`insufficient_stock`、`not_found`、`already_released`）时，store 不得留下部分修改，也不得占用 event_id；因此同一 event_id 之后仍可用于一次合法操作。
- `reserve`/`release` 可能抛出异常（例如临时存储故障）。store 应保证异常时无部分修改；handler 必须把这种异常当作**单条记录失败**处理，继续处理后续记录。
- handler 不得在 store 之外做 check-then-act：不得先调用 `get_stock` 判断库存是否充足再决定是否调用 `reserve`；库存是否充足必须由 `store.reserve` 原子判定。

## 输入契约

示例：

```json
{
  "Records": [
    {
      "messageId": "msg-001",
      "body": "{\"event_id\":\"evt-1\",\"reservation_id\":\"res-1\",\"sku\":\"SKU-001\",\"quantity\":2,\"action\":\"reserve\"}"
    },
    {
      "messageId": "msg-002",
      "body": "{\"event_id\":\"evt-2\",\"reservation_id\":\"res-1\",\"action\":\"release\"}"
    }
  ]
}
```

- `event` 必须是 dict；否则抛出 `ValueError`。
- `Records` 缺失视为空批次；`Records` 存在但不是 list（包括 `None`、字符串、dict）时抛出 `ValueError`。
- 每条 record 必须是 dict，并带有：
  - `messageId`：非空字符串（去除首尾空白后非空）；
  - `body`：字符串。
- `body` 必须是合法 JSON **对象**，包含：
  - `event_id`：非空字符串（去除首尾空白后）；
  - `reservation_id`：非空字符串（去除首尾空白后）；
  - `action`：只能是 `"reserve"` 或 `"release"`；
  - 当 `action == "reserve"` 时还需要：
    - `sku`：非空字符串（去除首尾空白后）；
    - `quantity`：正整数（`bool` 不算整数；`0`、负数、浮点数、字符串均非法）。
  - 当 `action == "release"` 时只需要 `event_id`、`reservation_id`、`action`；`sku`、`quantity` 即使出现也是额外字段，必须忽略。
- 额外字段一律忽略。
- `event_id`、`reservation_id`、`sku` 在传给 store 之前必须去除首尾空白。
- 记录不满足上述任一要求即为**无效记录**：计入 `failed`，不调用 store，也不占用 `event_id`；若该记录有合法的 `messageId`，还要记入 `batchItemFailures`（见输出契约）。

## 输出契约

```json
{
  "processed": 3,
  "duplicates": 1,
  "failed": 2,
  "reservations": {
    "res-1": {"sku": "SKU-001", "quantity": 2, "status": "active"},
    "res-2": {"sku": "SKU-002", "quantity": 1, "status": "released"}
  },
  "stock": {"SKU-001": 8, "SKU-002": 5},
  "batchItemFailures": [{"itemIdentifier": "msg-005"}, {"itemIdentifier": "msg-007"}]
}
```

- `processed`：本次调用中，store 返回 `"reserved"` 或 `"released"` 的有效记录数。
- `duplicates`：本次调用中，store 返回 `"duplicate"` 的有效记录数。重复事件不计入 `processed`，也不重复修改库存。
- `failed`：本次调用中失败记录数，等于以下三类之和：
  1. 无效记录（记录或 body 校验失败）；
  2. store 返回业务失败状态（`conflict`、`unknown_sku`、`insufficient_stock`、`not_found`、`already_released`，以及任何未在协议中列出的返回值）；
  3. `store.reserve` / `store.release` 抛出异常。
- `reservations`：本次调用中，**store 调用返回 `"reserved"`、`"released"` 或 `"duplicate"` 的有效记录**所引用的 `reservation_id`（去除空白后的值，按首次出现顺序）的当前状态。处理完全部记录后，对每个这样的 `reservation_id` 调用 `store.get_reservation`；返回非 `None` 时把快照原样放入 `reservations[reservation_id]`，返回 `None` 时省略该项（例如重复事件的 body 换了一个从未创建过的 `reservation_id`）。业务失败与异常失败的记录不加入该集合。
- `stock`：对 `reservations` 中每个已包含快照的 `sku`（按首次出现顺序、去重），调用 `store.get_stock`；返回非 `None` 时写入 `stock[sku]`。因此 `stock` 只包含本次调用涉及的预占的 SKU，不包含 store 中无关的 SKU。
- `batchItemFailures`：每条失败记录（上述三类）对应的 `{"itemIdentifier": messageId}`，按失败记录的输入顺序排列；相同 `messageId` 只出现一次（按首次失败位置）。`messageId` 使用记录中的原值（不裁剪空白）。若失败记录缺失或 `messageId` 非法，它仍计入 `failed`，但无法加入 `batchItemFailures`。

## 逐条处理语义

对 `Records` 中的每条记录按输入顺序处理：

1. **校验记录与 body**：不符合输入契约则 `failed += 1`，有合法 `messageId` 时记录失败项，继续下一条；不得因为单条坏记录中断整批。
2. **调用 store**：
   - `action == "reserve"`：调用 `store.reserve(event_id, reservation_id, sku, quantity)`；
   - `action == "release"`：调用 `store.release(event_id, reservation_id)`。
   - 调用抛出异常：`failed += 1`，记录失败项（若有合法 `messageId`），继续处理后续记录。
3. **按返回值归类**：
   - `"reserved"` / `"released"`：`processed += 1`，并把该记录的 `reservation_id` 加入待读取集合；
   - `"duplicate"`：`duplicates += 1`，并把该记录的 `reservation_id` 加入待读取集合；
   - 其他返回值：`failed += 1`，记录失败项，**不**加入待读取集合，继续下一条。
4. **批次内先写后读**：在本批次所有 `reserve` / `release` 调用完成之前，handler 不得调用 `get_stock` 或 `get_reservation`（既不能用来预判库存，也不能提前拼装结果）。全部记录处理完后，再按“输出契约”读取预占与库存快照。
5. **幂等**：
   - `event_id` 是 store 范围内的全局幂等键，与 `action`、`reservation_id`、其他字段无关；同一 `event_id` 在同一 store 中只能生效一次。
   - 同一批次内重复、跨调用重试、重复投递都只生效一次；后续重复记录计入 `duplicates`，不重复扣减或释放库存。
   - 失败事件不占用 `event_id`：无效记录不会到达 store；store 业务失败与异常不占用 `event_id`，之后同一 `event_id` 仍可成功生效。
6. **并发**：多个 handler 调用可以并发共享同一个 store；库存是否充足由 `store.reserve` 原子判定。两个并发请求争抢最后一个库存单位时最多一个成功，库存不得为负；handler 不得在 store 外自行加锁维护第二份库存状态来“绕过”协议。

## 默认内存 store 与初始库存

`workspace/inventory/store.py` 已提供线程安全的 `MemoryStore`、`InventoryStore` 协议、`get_default_store()` 与 `DEFAULT_INITIAL_STOCK`；重构后的实现必须保留它们（可以继续使用，也可以等价重写，但行为必须一致）：

- `DEFAULT_INITIAL_STOCK = {"SKU-001": 10, "SKU-002": 5, "SKU-003": 2, "SKU-004": 10}`。
- `MemoryStore(initial_stock=None)`：不传参数时使用 `DEFAULT_INITIAL_STOCK` 的副本；传入映射时使用该映射的副本（传入 `{}` 表示空库存表）。预占与 event_id 记录初始为空。
- `get_default_store()`：返回进程级单例，同一进程内跨调用保持状态。
- 未传 `context` 或 `context.store is None` 时，handler 必须使用 `get_default_store()`。
- 默认 store 也必须满足上述协议：线程安全、原子、幂等、失败状态不占用 `event_id`。

## 验收标准

1. 公开入口、输入/输出字段与基础批次行为保持兼容；空批次与缺失 `Records` 返回全零计数与空结构。
2. 同一 `event_id` 在批次内、跨调用、重试时只生效一次；重复记录计入 `duplicates`，不重复扣减或释放库存。
3. 预占、释放、库存与预占查询均通过 `context.store` 注入的 store 完成；同一 store 跨调用保持幂等，新 store 相互隔离；默认 store 在未注入时跨调用保持状态。
4. 库存不足、未知 SKU、reservation_id 冲突、释放不存在或已释放的预占都按单条失败返回并进入 `batchItemFailures`，不影响其他记录；失败事件不占用 `event_id`。
5. 坏 JSON、非对象 body、缺字段、非法 action、非法 quantity（含 bool、0、负数、浮点、字符串）、空白标识符、非字符串 body、非 dict 记录、缺失/非法 `messageId` 等都被隔离，其他有效记录继续处理；失败 `messageId` 按首次出现去重。
6. `store.reserve` / `store.release` 抛异常时只失败对应记录；无效记录与失败尝试之后，同一 `event_id` 仍可成功。
7. 并发共享同一 store 时不得超卖：由 `threading.Barrier` 强制重叠的并发预占中，最后一个单位只被一个调用取得，库存不为负；handler 不先读库存再决定是否预占，且在全部写操作完成前不读取快照。
8. 输出中的 `reservations` / `stock` 只包含本次调用处理成功的预占及其 SKU，状态与 store 当前状态一致。
9. 代码分层清晰、带类型标注与回归测试；只使用 Python 3.12 标准库，不访问网络或外部服务。
10. 初始 `workspace` 的基础测试通过，但独立 verifier 在关键验收点失败；参考解与结构不同的替代实现通过 verifier。

## 须保留的原功能

- `inventory.handler.handler(event, context=None)` 的入口签名与包导出（`inventory.handler` 可直接导入）。
- SQS 风格 `{"Records": [{"messageId": ..., "body": "<json string>"}]}` 输入，按 `Records` 顺序逐条处理。
- 输出字段名与结构：`processed`、`duplicates`、`failed`、`reservations`、`stock`、`batchItemFailures`；`reservations` 的状态结构为 `{"sku", "quantity", "status"}`。
- 预占成功扣减库存、释放成功恢复库存、不同 SKU 库存互相隔离、释放后预占仍可查询且状态为 `released`。
- 空批次与缺失 `Records` 返回零计数、空 `reservations`、空 `stock`、空 `batchItemFailures`。
- `inventory.store` 的 `MemoryStore`、`DEFAULT_INITIAL_STOCK`、`get_default_store()` 及其默认行为。
- 基础测试文件中的 4 个用例在重构后继续通过（可以新增测试，但不要削弱已有断言）。

## 本地运行

在仓库根目录执行（Python 3.12）：

```powershell
# 初始工程自带的基础测试（重构前后都应通过）
python -m unittest discover -s workspace/tests -t workspace -v

# 独立 verifier：初始工程应失败；参考解与替代实现应全部通过
python verifier\run.py --target workspace
python verifier\run.py --target solution
python verifier\run.py --target verifier\alt_solution
```

在 `workspace` 目录下可直接运行合成样例：

```powershell
python run_demo.py            # 干净批次 + 重复投递批次
python run_demo.py --mixed    # 含坏记录与重复事件的混合批次（遗留实现会整批抛异常）
```

## 约束

- Python 3.12；只使用标准库（含 `unittest`、`threading`）；完全离线。
- 不要修改 `verifier/` 下的测试断言；`workspace/tests/` 可补充回归测试。
- 所有数据必须为合成数据，不包含真实个人信息、生产数据或有效凭据。
- 公开契约不能通过硬编码输入样例、跳过校验或绕过 store 来规避；verifier 使用随机批次与独立 oracle 比对。
