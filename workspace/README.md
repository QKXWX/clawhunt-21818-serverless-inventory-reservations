# 初始 workspace

这是待重构迁移的遗留实现。`inventory.handler.handler` 目前把所有逻辑放在一个同步函数里，使用进程内全局字典保存库存与预占，没有使用 `inventory.store`，也没有正确处理重复投递、部分失败、并发与释放语义。

```powershell
# 在 workspace 目录下
python -m unittest discover -s tests -v
python run_demo.py            # 干净批次 + 重复投递批次
python run_demo.py --mixed    # 含坏记录与重复事件的混合批次
```

- `inventory/store.py` 已提供线程安全的 `MemoryStore` 与完整的 store 协议（`reserve` / `release` / `get_stock` / `get_reservation`），但遗留 handler 尚未使用它。
- `examples/initial_stock.json` 是默认初始库存目录；`examples/events_batch.json`、`examples/events_retry.json`、`examples/events_mixed.json` 是合成事件样例。
- 遗留实现跑 `run_demo.py` 时，第二个“重复投递”批次仍会被再次扣减库存，可以直接观察到幂等缺陷；跑 `run_demo.py --mixed` 会因坏记录整批抛异常。重构后应分别得到重复计数与部分失败结果。

公开入口、输入输出契约和验收要求见仓库根目录的 [task.md](../task.md)。
