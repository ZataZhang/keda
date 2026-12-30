# rv-2 · 当前 manifest 分项复跑

- Recovery attempt 13：`uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放 item 2，18.9s，PASSED。

- 命令：`uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 2`
- 当前结果：Recovery attempt 2 的 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 重放此命令，item 2 为 PASSED，耗时 10.0s。隔离数据库记录监督修复额度 2/2；诊断要求人工处理，确认返回 exit 4，修复执行记录未增加。
- red control：持久化额度耗尽后再申请监督恢复；若仍能派发、没有显示旧新提交差异或新增修复执行，探针断言失败。
- 判定边界：仅覆盖本地额度拒绝与版本漂移；没有调用真实监督服务。
