# 参考解说明

参考解把遗留的单体函数拆分为五层：

- `validation.py`：记录 body 的 JSON 解析、字段校验、标识符裁剪，产出 `ReserveCommand` / `ReleaseCommand`；
- `rules.py`：action 常量、store 状态常量与“成功 / 重复 / 失败”归类规则；
- `store.py`：线程安全、幂等、原子的内存 store（`MemoryStore`）与默认单例；
- `domain.py`：按输入顺序处理批次、隔离单条失败、统计计数，先完成全部写操作再读取预占与库存快照；
- `handler.py`：保持公开入口，优先使用 `context.store`，否则使用默认 store。

公开契约和验收要求见仓库根目录的 [task.md](../task.md)。在仓库根目录运行：

```powershell
python verifier\run.py --target solution
```
