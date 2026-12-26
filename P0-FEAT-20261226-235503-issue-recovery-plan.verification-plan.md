# 验证计划

## 范围

通过 `kc recover` 真实 CLI 诊断持久化父子工作流，确认取证失败只显示为 `resume_evidence`，并核对检查通过记录、工作树内容及 HEAD 漂移时旧计划会失效。通过独立 SQLite 和真实本地 Git worktree 检验监督额度耗尽与分支新提交。真实远端认领、Issue 标签、PR 草稿与评论回执必须在隔离 GitHub 环境中验证；本次没有该环境，因此不执行远端写入。

## 已执行

- `uv run pytest tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_recover_publish.py tests/test_cli_schema.py -q --no-testmon`：66 passed。
- `just test`：113 passed；测试与 lint 标记绑定到当前 worktree 内容。
- `just lint --reuse`：重复、架构、规范一致性和文件行数检查通过。
- `SKIP=check-test-flag just lint --full`：全仓 pre-commit lint 通过。
- `uv run mkdocs build --strict`：构建成功，输出仅包含仓库已有未纳入 nav 的 prototype 页面提示。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 1` 与 `--item 2`：从真实 `kc` CLI 读取隔离 SQLite 持久化记录，并使用临时 Git worktree 和独立 HOME。
- 取证样本诊断返回 `resume_evidence`；历史显示 `check=succeeded`、`prd=succeeded`、`evidence=failed`。
- 从检查节点记录移除 `worktree_digest` 后，旧计划以 exit 5 冲突拒绝，新诊断为 `reconcile`。
- 预览后增添未跟踪文件或新建 Git commit，再应用旧计划均以 exit 5 冲突拒绝；工作树复原后诊断回到 `resume_evidence`。
- 监督样本预置两次修复激活并在记录旧提交后创建新提交；CLI 显示 `used=2, limit=2, remaining=0`、新旧提交及 `request_human`。应用计划以 exit 4 拒绝，SQLite 仍为两条预置记录。
- `test_failed_evidence_dispatches_only_evidence_then_independent_verifier` 验证受控阶段边界下续跑只执行 evidence、commit、verifier、publish，保留已通过的 check。
- `uv run pytest --no-testmon -q tests/test_delivery_continuation.py::test_live_claim_blocks_recovery`：1 passed，仅覆盖既有执行路径遇到活跃认领时拒绝恢复。

## 未完成

- 没有运行真实远端 `--apply-plan`，因此没有证明 Issue 连续确认两次只派发一次、原草稿状态被保留或新的独立验证在远端完成。
- 没有在隔离远端测试预览后他人接管、评论写入成功但回执丢失的竞态；没有触碰真实 GitHub。
- rv-1 与 rv-2 的真实 CLI 原始输出分别为 `rv-1-cli-recovery-probe.json` 和 `rv-2-budget-cli-probe.json`。rv-3 单测不穿过 `kc recover` CLI 或隔离远端。

rv-1/2 的本地 fail-closed 反例已采集，rv-3 的负向控制未执行，完整 §7.6 验收仍未完成。所有 PRD 验收框保持未勾选，状态继续为验证阻塞；最终独立验证必须在隔离 forge 中重新运行完整入口并保留新进程回读。
