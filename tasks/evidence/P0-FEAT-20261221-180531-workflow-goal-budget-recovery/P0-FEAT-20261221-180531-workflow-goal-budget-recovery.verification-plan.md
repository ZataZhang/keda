# 执行预算与安全恢复 · 验证计划

- PRD：交付前 `tasks/pending/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md`；runner 归档后 `tasks/archive/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md`
- 结构化 manifest：`evidence.json`
- 验证层级：隔离沙盒中的真实 CLI、真实子进程、真实 SQLite、真实文件与独立调用账本。
- 夹具边界：仅 Agent 行为和本地外部写入端点由确定性脚本控制；工作流判断、状态迁移、事务、认领与命令入口均使用产品实现。
- 每个场景使用新的临时目录、Git 仓库、配置和数据库；终态由新的 `run-show` 进程读取。失败对照先于或与正例分开保存，不用退出码 0 代替行为断言。

## RV 执行矩阵

| 项目 | 正向命令（仓库根目录执行） | 负控与预期变红 | 证据 |
| --- | --- | --- | --- |
| rv-1 | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv1_second_turn.py` | 加 `--negative-control`，Agent 始终只报计划；应因没有第二轮交付物退出 1 | `rv-1-review.txt`、`rv-1-negative-control.txt` |
| rv-2 | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv2_budget_limits.py` | 加 `--negative-control`，空转上限改为 3；应因第三轮被放行退出 1 | `rv-2-budget-limits.txt`、`rv-2-negative-control.txt` |
| rv-3 | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv3_concurrent_recovery.py` | 加 `--negative-control`，分别撤掉只读回执、让旧写入子进程在父 CLI 被杀后继续存活；两项成功断言的失败原因应汇总为一次 `AssertionError` 并退出 1，不得互相遮蔽 | `rv-3-concurrent-recovery.txt`、`rv-3-negative-control.txt` |
| rv-4 | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv4_unknown_and_takeover.py` | 加 `--negative-control`，省略取消且回执明确 missing；应因自动补写退出 1 | `rv-4-unknown-and-takeover.txt`、`rv-4-negative-control.txt` |
| rv-5 | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv5_usage_restart.py` | 加 `--negative-control`，去掉会话累计语义；应因增量累计为 200 而非 100 退出 1 | `rv-5-usage-restart.txt`、`rv-5-negative-control.txt` |
| 槽位 6（Issue 尾部附件链接行被 runner 解析为清单项，非新增业务 oracle） | `uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv6_plan_contract.py` | 加 `--negative-control`，在临时副本篡改 05 计量契约“重启不刷新额度”；应因契约子串断言失败退出 1 | `rv-6-plan-contract.txt`、`rv-6-negative-control.txt` |

每条命令都自终止，不用 `|| true` 或其他兜底。manifest 的 `RV*_PASS` 与禁止 `Traceback` 断言先通过 `kc evidence check` 自检。

## 回归与文档门禁

```bash
uv run pytest --no-testmon -q tests/test_workflow_goal_recovery.py tests/test_workflow_execution.py tests/test_workflow_completion.py tests/test_workflow_cli_recovery.py tests/test_workflow_owned_delivery.py tests/test_agent_runner_run_history.py tests/test_kedacode_operator_skill.py
just test
just lint --full
just lint --reuse
uv run mkdocs build --strict --site-dir "$(mktemp -d)"
```

另核对 `kc schema --json` 中的 `workflow cancel` 与 `workflow run --max-nodes`，并检查 RV 脚本只位于证据目录、不进入代码 diff。

## 独立复核与归档边界

runner 在最终提交和干净工作树上执行独立 verifier。执行方不代勾 Human-Confirmed，不把本地自检写成独立 PASS；独立复核槽位标记为 runner-owned。PRD 归档由 runner 独占执行。
