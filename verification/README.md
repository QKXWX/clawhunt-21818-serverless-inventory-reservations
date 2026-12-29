# 验证原始输出

- 环境：Windows 11 x64（Windows NT 10.0.26300.0，Windows 11 专业工作站版），Python 3.12.14，无第三方依赖，离线运行。
- 记录日期：2026-12-29。
- 以下 `.txt` 文件是实际运行命令捕获的原始输出（stdout + stderr 合并流）；耗时数字随运行机器变化。`exit_codes.json` 记录命令、退出码、测试数量与结果摘要。
- 为保护本机隐私，所有 `.txt` 仅将本机绝对路径替换为 `<repo>` / `<python>` / `<venv>` / `<home>`，其余输出保持原样。

| 文件 | 命令 | 退出码 | 实际结果摘要 |
|---|---|---:|---|
| `workspace_basic.txt` | `python -m unittest discover -s workspace/tests -t workspace -v` | 0 | `Ran 4 tests ... OK` |
| `workspace_verifier.txt` | `python verifier/run.py --target workspace` | 1 | `Ran 20 tests`；`FAILED (failures=3, errors=19)` |
| `solution_verifier.txt` | `python verifier/run.py --target solution` | 0 | `Ran 20 tests ... OK` |
| `alt_verifier.txt` | `python verifier/run.py --target verifier/alt_solution` | 0 | `Ran 20 tests ... OK` |
| `verify_all.txt` | `python scripts/verify_all.py` | 0 | 四项检查全部 PASS |

初始 workspace 的 verifier 失败是基准题初始遗留实现的实际测试结果，用于证明任务有可测量的改进目标；失败均来自遗留实现的目标缺陷（忽略注入 store、库存不足/坏记录抛异常、无幂等），不是 ImportError、语法错误或运行环境问题。参考解与结构不同的替代实现均通过同一套 20 项外部行为测试。
