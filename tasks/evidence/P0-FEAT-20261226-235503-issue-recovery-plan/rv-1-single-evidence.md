# rv-1 · 同一提交取证步骤失败

**状态：部分验证，仍阻塞完整验收。** 真实 CLI 现在能在生产形态的父子运行中定位单独失败的取证节点；提交漂移、工作树内容变化和取证检查证明丢失都会使旧计划拒绝。真实 `--apply-plan` 的两次确认、远端排队及原草稿保留仍未在隔离 GitHub 环境验证。

## 真实 CLI 观察

运行：

```bash
uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py
```

脚本创建临时 Git worktree 和独立 SQLite，写入内置 `delivery` / `commit-stages` 冻结定义的父子运行后，通过 `uv run kc recover --repo-id keda --issue <N> --diagnose --json` 诊断。最初结果为 `action=resume_evidence`，可信进度为 `evidence`；子流程历史可见 `check=succeeded`、`prd=succeeded`、`evidence=failed`。证据 JSON 在 `repair-cli-probe.json`。

## 负向控制

- 诊断后从 SQLite 中移除已通过检查的工作树摘要，再用旧 `plan_id` 调用真实 CLI：退出码 `5`；新诊断为 `reconcile`，不再建议接续取证。
- 诊断后增加未跟踪文件，再用旧 `plan_id` 确认：退出码 `5`。移除文件后重新诊断恢复为 `resume_evidence`。
- 诊断后在临时分支创建真实 Git commit，再用旧 `plan_id` 确认：退出码 `5`，错误为恢复事实已变化。

定向执行器测试 `tests/test_delivery_continuation.py::test_failed_evidence_dispatches_only_evidence_then_independent_verifier` 通过：调用序列为 `evidence`、`commit`、`verifier`、`publish`，已通过的 `check` 不重新派发。该测试在阶段执行器与发布边界使用测试替身，证明的是本地续跑编排；它不能替代通过真实 CLI 确认与验证远端草稿保留。

## 未覆盖

- 未通过真实 `--apply-plan` 触发 Issue 排队；这会写远端 Issue 标签，需要隔离 GitHub 环境。
- 未确认连续两次确认只排队一次，也未通过真实 Issue/PR 核对原草稿状态。
- 后续独立验证仍由续跑路径执行，但本次未在真实发布环境走完整验证。
