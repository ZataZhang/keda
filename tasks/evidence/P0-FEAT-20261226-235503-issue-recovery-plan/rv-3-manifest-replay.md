# rv-3 · 当前 manifest 分项复跑

- Recovery attempt 13：`uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放 item 3，10.2s，PASSED；此项仍只证明接管后的旧计划冲突拒绝，不证明评论回执丢失路径。

- 命令：`uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv3_recovery_cli_probe.py`
- 当前结果：Recovery attempt 2 的 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 重放此命令，item 3 为 PASSED，耗时 5.7s。预览后由接管方提交新版本，旧计划 exit 5；新进程读回 `request_human`，executions=1、attempts=0。
- red control：预览后变更提交再以旧 plan_id apply；若冲突未拒绝或执行/attempt 计数增加，探针断言失败。
- 未覆盖：真实 forge 评论保存后丢响应、评论 ID 新进程回读及权限拒绝尚未执行。批量 fail-closed 命令不属于此项正向证据，也不据此宣称 FR-4 完成。
