# 验证计划

## 状态

⏸️ 验证阻塞。PRD 要求 rv-1、rv-2、rv-3 均通过隔离真实 `kc` 入口运行，且每项先做负向控制，再做修复后的绿态运行。本轮没有完成这些真实入口场景，因此不将定向 pytest 或文档构建替代为 RV 通过。

| Item | 必需入口 | 本轮状态 | 缺失证据 |
|---|---|---|---|
| rv-1 | `kc daemon run`、外部 gh/Agent 边界替身、重启和新进程 SQLite 读回 | BLOCKED | A/B 场景、red/green、调用计数、原 PR 身份 |
| rv-2 | `kc run --workflow` 与 daemon 接续 | BLOCKED | retry_budget 1/0 两组、尝试与上游计数、red/green |
| rv-3 | `kc run --workflow`、外部请求历史和新进程读回 | BLOCKED | 匹配/冲突/持续失败、权限拒绝、重复请求负控 |

已执行的代码级验证：定向测试 `189 passed`；`just test` 核心档 `149 passed, 298 deselected`；`uv run mkdocs build --strict` 通过。它们只支持窄代码修复结论，不满足 §7.6。
