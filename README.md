# Serverless 库存预占处理器：重构迁移基准题

这是一个中等难度的 Serverless 函数重构迁移基准题，包含任务说明、初始工程、参考解、独立 verifier 和一个结构不同的替代正确实现。全部代码与数据为原创/合成，只使用 Python 3.12 标准库与 `unittest`、`threading`，零第三方依赖，可在本地离线复现。

## 目录结构

```text
.
├── task.md                 # 给候选人的完整任务说明
├── VERIFICATION.md         # 本地验证记录（命令、结果、覆盖范围）
├── verification/           # 实际命令的原始输出与退出码
├── workspace/              # 初始工程（遗留实现 + 基础测试 + 合成样例）
├── solution/               # 参考解（通过 verifier）
├── verifier/               # 独立验收测试与替代正确实现
│   └── alt_solution/       # 结构不同的正确实现（通过 verifier）
├── scripts/verify_all.py   # 一键复核全部四项预期结果
├── LICENSE
└── SOURCES.md
```

## 环境

- Python 3.12（已在 3.12.14 上验证）
- 不需要安装任何第三方依赖，运行过程完全离线

## 验证命令

在仓库根目录执行（使用 Python 3.12）：

```powershell
# 0. 一键复核四项预期结果（推荐）
python scripts\verify_all.py

# 1. 初始工程自带的基础测试（应通过）
python -m unittest discover -s workspace/tests -t workspace -v

# 2. 初始工程跑 verifier（应失败，体现待完成的重构迁移目标）
python verifier\run.py --target workspace

# 3. 参考解跑 verifier（应全部通过）
python verifier\run.py --target solution

# 4. 替代正确实现跑 verifier（应全部通过）
python verifier\run.py --target verifier\alt_solution
```

## 设计要点

- **公开契约不变**：入口仍是 `inventory.handler.handler(event, context=None)`，输入 SQS 风格批次事件，输出 `processed`、`duplicates`、`failed`、`reservations`、`stock` 与 `batchItemFailures`。
- **幂等**：`event_id` 是 store 范围内的全局幂等键；同批次、跨调用、重复投递只生效一次，重复记录计入 `duplicates`；失败事件不占用 `event_id`。
- **原子预占与释放**：库存是否充足由 `store.reserve` 原子判定；释放、查询也全部走 store 协议；handler 不在 store 外做 check-then-act，也不在全部写操作完成前读取快照。
- **部分失败**：坏 JSON、缺字段、非法数量、库存不足、未知 SKU、预占冲突、释放不存在或已释放、store 异常都按单条失败隔离，失败项以 `batchItemFailures` 返回。
- **依赖注入与可测试性**：handler 使用 `context.store` 注入的存储；未注入时使用进程级默认内存 store（初始库存目录固定，跨调用保持状态）。
- **并发安全**：verifier 用带 `threading.Barrier` 的 store 强制两个/四个并发调用在 `reserve` 处重叠，验证最后一个库存单位只成功一次、库存不为负，不依赖机器速度或概率。
- **反规避**：verifier 使用固定 seed 的随机混合批次与独立 oracle 比对完整结果及 store 最终状态，并校验 store 调用顺序与两种结构不同的正确实现。

## 来源与许可

全部代码与合成数据为本单原创，采用 MIT 许可。详见 [SOURCES.md](SOURCES.md) 与 [LICENSE](LICENSE)。
