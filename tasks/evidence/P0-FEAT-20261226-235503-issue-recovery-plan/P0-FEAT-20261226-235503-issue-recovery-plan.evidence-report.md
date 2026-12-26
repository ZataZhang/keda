## 人审导航 / Human Review Navigation

本次 PRD 仍处于 `⏸️ 验证阻塞`，尚未请求人工作出行为验收。

| 项目 | 当前呈递 | 观察与限制 |
|---|---|---|
| rv-1 · 取证单次接续 | [rv-1-single-evidence.md](rv-1-single-evidence.md) | 真实 CLI 找到父子图中的单独取证失败；检查摘要丢失、工作树变化和新提交均让旧计划拒绝。远端排队、重复确认幂等及原草稿回读未完成。 |
| rv-2 · 预算与版本 | [rv-2-budget-version-evidence.md](rv-2-budget-version-evidence.md) | 真实 CLI 显示 `2/2` 额度耗尽与新旧提交，拒绝应用；隔离样本没有调用付费监督。真实 PR 审核没有运行。 |
| rv-3 · 接管与回执 | [rv-3-claim-receipt-evidence.md](rv-3-claim-receipt-evidence.md) | live-claim 单测通过；真实 `kc recover` 接管复查与隔离 forge 丢回执场景未执行，仍阻塞。 |

脚本与分项运行输出保存在 `scripts/rv1_recovery_cli_probe.py`、`rv-1-cli-recovery-probe.json` 和 `rv-2-budget-cli-probe.json`。探针使用真实 `kc` CLI、Git worktree 和 SQLite；没有录制视频，因为本次没有真实用户可见远端流程可供展示。上述证据不能替代 rv-1 的完整用户流程验收。

## 实现与检查

- `uv run pytest --no-testmon -q tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_recover_publish.py tests/test_cli_schema.py tests/test_kedacode_operator_skill.py`：96 passed。
- `CI=1 just test`：lint passed；AST 选集明确判定本次跟踪改动仅为文档/证据文件，跳过 Python 测试并写入带原因的标记。专项测试已实际执行。
- `just lint --reuse`：jscpd、Python 重复检测、架构、规范一致性和文件行数检查均通过。
- `SKIP=check-test-flag just lint --full`：通过，用于在 lint 修复文件格式后重新生成 lint 标记。
- `uv run mkdocs build --strict`：成功；输出了仓库现有未纳入导航的 prototype 页面提示。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 1` 与 `--item 2`：真实 CLI 通过独立 HOME、临时 worktree 与 SQLite 分项运行；探针不写共享 `.git/config`。
- `uv run pytest --no-testmon -q tests/test_delivery_continuation.py::test_live_claim_blocks_recovery`：1 passed，仅为 rv-3 的单位级局部证据。
- `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：manifest 三条命令复跑 3/3 passed；这不把 rv-3 的部分单测提升为完整 oracle 通过。
- `uv run mkdocs build --strict`：成功；只有仓库现有 prototype 页面未加入导航的提示。
- 探针中的 stale plan 控制：移除已通过检查的 `worktree_digest`、增加未跟踪内容、创建新 Git commit 后分别应用旧计划；退出码依次为 5、5、5。耗尽监督预算的应用退出码为 4，已有修复记录数未增加。
- 定向续跑测试确认调用顺序为 `evidence` → `commit` → `verifier` → `publish`，已通过的 check 不重跑。
- 当前证据尚不包含两次真实计划确认、远端 Issue 标签写入、PR 草稿回读、监督服务调用或评论丢回执；没有对真实 GitHub 执行写操作。

## RV 状态

rv-1 和 rv-2 的本地真实入口反例已有可复查记录，但 PRD 要求的完整接续与远端状态复核未完成；rv-3 未能在隔离远端执行，rv-1 主演示视频也尚未录制。所有 PRD 验收框保持未勾选，独立 verifier 仍需另行运行。本报告不代表 PRD 已通过或可接受。
