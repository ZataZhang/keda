# rv-2 · 监督额度耗尽与新提交

**状态：本地真实 CLI 负例已验证；外部监督流程仍阻塞。** CLI 显示修复额度为 `0/2`、记录与当前提交，并把动作降为 `request_human`。对该计划执行 `--apply-plan` 以退出码 `4` 拒绝，持久化的修复节点数仍为 2。

运行：

```bash
uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 2
```

脚本使用临时 Git worktree 和独立 SQLite，实际创建新 Git commit。CLI 原始回读在 `rv-2-budget-cli-probe.json`；本次记录提交为 `697cb8697970d5d5259b0b9035d34256ba9243c4`，观察到的新提交为 `f44ec890349e04ce9be7a667c8facbad793c007b`。真实 CLI 输出：

```json
{
  "budget_action": "request_human",
  "budget_remaining": {"used": 2, "limit": 2, "remaining": 0},
  "budget_reason": "监督修复额度已耗尽（2/2）；不会重新调用监督或修复执行器；记录提交 697cb8697970d5d5259b0b9035d34256ba9243c4，当前提交 f44ec890349e04ce9be7a667c8facbad793c007b，旧结果失效",
  "exhausted_apply_exit": 4,
  "repair_dispatch_count": 2
}
```

计划应用在构造 GitHub 客户端或监督执行器前因 `request_human` 被拒绝；拒绝后 SQLite 仍只有预置的两条修复激活记录，没有新增派发。没有调用付费监督模型。

本项证明本地 CLI 可识别额度耗尽与本地分支版本漂移，并拒绝旧计划。未连接真实 PR/监督评论或付费监督服务；未验证外部审核通过记录在 GitHub 上的状态呈现，因此保留这些限制。
