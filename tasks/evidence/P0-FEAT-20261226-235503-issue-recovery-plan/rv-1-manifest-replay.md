# rv-1 · 当前 manifest 分项复跑

- Recovery attempt 13：`uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放 item 1，35.4s，PASSED。

- 命令：`env -u GH_TOKEN -u GITHUB_TOKEN -u GITHUB_ENTERPRISE_TOKEN uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 1 && uv run pytest -q --no-testmon tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py`
- 当前结果：Recovery attempt 2 的 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 重放此命令，item 1 为 PASSED，耗时 28.5s。CLI 负控观察到移除检查证明、工作树变化和新提交后的旧计划均 exit 5；专项测试实际运行并通过（测试数量由当前输出决定）。
- 判定边界：只证明本地真实 CLI/Git/SQLite 漂移拒绝和恢复/CLI 测试；不证明双次远端 apply-plan、原草稿回读或独立验证等待。
- red control：探针移除检查证明、改变内容或提交新版本后继续使用旧 plan_id；若产品仍接受任一计划，探针断言失败。
