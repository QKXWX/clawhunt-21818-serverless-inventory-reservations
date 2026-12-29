# Verifier

独立验收测试，按 `task.md` 的公开契约进行外部行为断言，不依赖参考解的内部模块结构。

## 运行

在仓库根目录：

```powershell
python verifier\run.py --target workspace             # 预期失败
python verifier\run.py --target solution              # 预期全部通过
python verifier\run.py --target verifier\alt_solution # 预期全部通过
```

`run.py` 通过 `INVENTORY_TARGET_ROOT` 指定被测的 `inventory` 包；每个目标在独立的 `unittest` 子进程中运行，避免模块缓存串扰。`support.py` 只导入目标包公开导出的 `handler`，不导入参考解内部模块。

## 覆盖范围

- 空批次、缺失 `Records` 与基础预占/释放/多 SKU 隔离
- 输出中的 `reservations` / `stock` 只包含本次调用涉及的预占与 SKU
- `event_id` 在批次内、跨调用、跨 action 的全局幂等；新 store 隔离；默认 store 跨调用保持状态
- 库存不足、未知 SKU、`reservation_id` 冲突、释放不存在/已释放等业务失败，以及失败不占用 `event_id`
- 坏 JSON、非对象 body、缺字段、非法 action、非法 quantity（含 bool、0、负数、浮点、字符串）、空白标识符、非字符串 body、非 dict 记录、缺失/非法 `messageId`
- `store.reserve` / `store.release` 抛异常只影响对应记录
- 失败 `messageId` 按首次出现去重
- 非 list `Records` / 非 dict event 抛出 `ValueError`
- handler 不预检库存：通过 store 调用记录断言所有 `reserve` / `release` 先于任何 `get_stock` / `get_reservation`
- 固定 seed 的随机混合批次（4 次调用，含跨调用重复）与独立 `InventoryOracle` 比对完整结果及 store 最终状态
- 并发预占：`BarrierStore` 用 `threading.Barrier` 强制 2 个线程争抢最后 1 个单位、4 个线程争抢 2 个单位；barrier 与线程 join 均带超时，断言成功数、库存与预占状态

## 替代正确实现

`alt_solution/inventory` 是单文件、类式结构的另一种正确实现（自带原子 store、`_Tally` 数据类与 `InventoryBatch` 处理器），与参考解不共享模块；它必须通过同一套 verifier，证明测试没有绑定某一种内部实现。

## 辅助实现

- `VerifierStore`：独立实现协议并记录全部调用；`BarrierStore` 在 `reserve` 入口加屏障；`FailingStore` 对指定 `event_id` 抛异常。
- `InventoryOracle`：独立状态机，负责校验、幂等、库存与快照语义，可用于多次调用共享状态。
