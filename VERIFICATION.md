# 验证记录

- 环境：Windows 11 x64（Windows NT 10.0.26300.0，Windows 11 专业工作站版），Python 3.12.14，无第三方依赖，离线运行。
- 记录日期：2026-12-29。
- 命令实际执行捕获的原始输出保存在 [verification/](verification/)；命令、退出码、测试数量与结果摘要见 [verification/exit_codes.json](verification/exit_codes.json)。

## 0. 一键复核

命令（在仓库根目录）：

```powershell
python scripts\verify_all.py
```

实际输出（原文见 [verification/verify_all.txt](verification/verify_all.txt)）：

```text
[PASS] initial workspace basic tests pass (exit 0)
[PASS] initial workspace fails advanced verifier (exit 1)
[PASS] reference solution passes verifier (exit 0)
[PASS] alternative correct implementation passes verifier (exit 0)
All verification expectations met.
```

退出码：0。

## 1. 初始 workspace 的基础测试

命令：

```powershell
python -m unittest discover -s workspace/tests -t workspace -v
```

实际运行结果：`Ran 4 tests`，`OK`，退出码 0。原始输出见 [verification/workspace_basic.txt](verification/workspace_basic.txt)。

覆盖空批次、单条预占、预占后释放、多 SKU 隔离。4 个用例都只使用遗留实现已经具备的基础行为，因此初始工程即通过；它们使用默认库存目录中互不相同的 SKU，避免默认 store 的模块级状态造成用例间顺序依赖。

## 2. 初始 workspace 跑独立 verifier

命令：

```powershell
python verifier\run.py --target workspace
```

实际运行结果：`Ran 20 tests`，`FAILED (failures=3, errors=19)`，退出码 1。原始输出见 [verification/workspace_verifier.txt](verification/workspace_verifier.txt)（其中本机绝对路径已脱敏为 `<repo>` / `<python>` / `<venv>` / `<home>`，其余输出保持原样）。

失败分布与原因：

- 3 个 `FAIL`：两个并发用例（遗留实现忽略注入 store，线程内因库存不足抛 `ValueError`）和默认 store 幂等重试用例（第二次调用仍返回 `processed=1`）。
- 16 个顶层用例 `ERROR`，其中 15 个各产生 1 条 error、`test_non_list_records_and_non_dict_event_raise_value_error` 的 4 个 `subTest` 各产生 1 条 error，共 `errors=19`。原因是遗留实现遇到库存不足、坏 JSON、非法 action 或非预期类型时直接抛异常中断整批，而不是返回部分失败结果。
- 1 个用例通过：空批次/缺失 `Records` 返回全零与空结构（遗留实现本来支持）。

这些失败均来自题目目标的遗留缺陷（没有使用 `context.store`、无幂等判重、无部分失败隔离、释放语义不完整），不是 `ImportError`、语法错误或运行环境问题。

## 3. 参考解跑 verifier

命令：

```powershell
python verifier\run.py --target solution
```

实际运行结果：`Ran 20 tests`，`OK`，退出码 0。原始输出见 [verification/solution_verifier.txt](verification/solution_verifier.txt)。

## 4. 替代正确实现跑 verifier

命令：

```powershell
python verifier\run.py --target verifier\alt_solution
```

实际运行结果：`Ran 20 tests`，`OK`，退出码 0。原始输出见 [verification/alt_verifier.txt](verification/alt_verifier.txt)。单文件、类式结构、自带原子 store 的替代实现与参考解不共享模块，但通过同一套外部行为测试。

## 5. 覆盖的关键行为

- 空批次、缺失 `Records`、`Records` 非 list、event 非 dict；
- 基础预占/释放、释放后状态查询、多 SKU 隔离、只输出本次调用涉及的预占与 SKU；
- 同批次重复 `event_id`、跨 action 重复 `event_id`、跨调用重试、新 store 隔离；
- 库存不足、未知 SKU、`reservation_id` 冲突、释放不存在/已释放、重复释放；
- 失败事件（无效记录、业务失败、store 异常）不占用 `event_id`，之后同一 `event_id` 可以成功；
- 坏 JSON、非对象 body、缺字段、非法 action、非法 quantity（bool、0、负数、浮点、字符串）、空白标识符、非字符串 body、非 dict 记录、缺失/非法 `messageId`；
- 失败 `messageId` 去重、`batchItemFailures` 顺序、无法表示的失败记录仍计入 `failed`；
- `store.reserve` / `store.release` 抛异常只影响对应记录；
- handler 不预检库存：store 调用记录中所有 `reserve` / `release` 先于任何 `get_stock` / `get_reservation`；
- 固定 seed `random.Random(20261229)` 生成 120 条混合记录，分 4 次调用（含跨调用重复）与独立 `InventoryOracle` 比对完整结果、store 最终库存/预占/已生效事件；
- `threading.Barrier` 强制重叠的并发预占：2 线程争抢最后 1 个单位、4 线程争抢 2 个单位，断言成功数、失败数、库存不为负、预占状态与生效事件数；barrier 超时 5 秒、线程 join 超时 20 秒，不会无限等待；
- 初始 workspace 基础测试通过但 verifier 关键用例失败、参考解通过、替代实现通过。

## 6. 补充自检

- `python -m compileall -q .`：退出码 0。
- 初始 workspace 下 `python run_demo.py`：退出码 0；第一批次 `processed=3`，随后“重复投递”批次仍 `processed=1` 并把 `SKU-001` 从 10 再次扣到 8，可直接观察幂等缺陷。
- 初始 workspace 下 `python run_demo.py --mixed`：退出码 1（坏 JSON 使整批抛异常）；同一混合样例由参考解处理时得到 `processed=2`、`duplicates=1`、`failed=3`、`stock={"SKU-003": 0, "SKU-004": 9}`。
- 两处临时变异验证（在仓库内临时目录进行，随后已删除，未保留为交付文件）：
  - 在参考解中让 handler 先调用 `get_stock` 预检库存再 `reserve`：verifier 退出码 1，`FAILED (failures=2)`，预检用例与随机 oracle 用例失败；
  - 在参考解中取消标识符首尾空白裁剪：verifier 退出码 1，`FAILED (failures=2)`，空白标识符用例与随机 oracle 用例失败。
  这说明 verifier 能区分“结果看似正确但违反先写后读/规范化约束”的实现。

## 7. 结论

四项预期结果均已实际复现：初始 workspace 基础测试通过（退出码 0），初始 workspace 被独立 verifier 拒绝（退出码 1），参考解与替代正确实现通过全部 20 项 verifier（退出码 0），一键复核脚本四项 PASS（退出码 0）。所有验证输出均为真实运行结果，未使用预期输出代替。
