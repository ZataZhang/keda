## 人审导航 / Human Review Navigation

本次 PRD 仍处于 `⏸️ 验证阻塞`，尚未请求人工作出行为验收。

| 项目 | 当前呈递 | 观察与限制 |
|---|---|---|
| rv-1 · 取证单次接续 | [rv-1-single-evidence.md](rv-1-single-evidence.md) | 真实 CLI 找到父子图中的单独取证失败；检查摘要丢失、工作树变化和新提交均让旧计划拒绝。远端排队、重复确认幂等及原草稿回读未完成。 |
| rv-2 · 预算与版本 | [rv-2-budget-version-evidence.md](rv-2-budget-version-evidence.md) | 真实 CLI 显示 `2/2` 额度耗尽与新旧提交，拒绝应用；隔离样本没有调用付费监督。真实 PR 审核没有运行。 |
| rv-3 · 接管与回执 | [rv-3-claim-receipt-evidence.md](rv-3-claim-receipt-evidence.md) | 真实 `kc recover` 预览后接管负控已复跑：旧计划 exit 5，fresh process 为 `request_human`，execution=1、attempts=0。隔离 forge 评论丢回执与权限分支未执行，仍阻塞。 |

本轮还修复了恢复计划的责任方输出和批量预览 parser；对应专项回归为 39 passed，完整逐项命令与当前原始输出见 `evidence.json`、`rv-1-owner-parser-tests.txt` 和三份 `rv-<n>-*` CLI 输出。manifest 自检结果为 3/3 passed。批量 apply 仍因缺少可认证安全步骤和预览三元组选项入口而拒绝；此拒绝是当前安全边界，不代表 FR-4 完成。

脚本与分项运行输出保存在 `scripts/rv1_recovery_cli_probe.py`、`rv-1-cli-recovery-probe.json` 和 `rv-2-budget-cli-probe.json`。探针使用真实 `kc` CLI、Git worktree 和 SQLite；没有录制视频，因为本次没有真实用户可见远端流程可供展示。上述证据不能替代 rv-1 的完整用户流程验收。

## 实现与检查

- `uv run pytest --no-testmon -q tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py::test_cli_parser_recover_missing_issue tests/test_cli_schema.py`：39 passed，覆盖 owner 推导、漂移后交由 human、批量预览 parser 和 CLI schema。
- `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：结构化 manifest 3/3 passed；命令输出对三项分别复跑，没有把局部负控提升为完整用户流程验收。
- `just test`：完整 lint 通过，项目本地增量测试 277 passed；覆盖本轮 owner、parser 与 CLI schema 变更。
- `CI=1 just test`：lint passed；AST 选集明确判定本次跟踪改动仅为文档/证据文件，跳过 Python 测试并写入带原因的标记。专项测试已实际执行。
- `just lint --reuse`：jscpd、Python 重复检测、架构、规范一致性和文件行数检查均通过。
- `SKIP=check-test-flag just lint --full`：通过，用于在 lint 修复文件格式后重新生成 lint 标记。
- `uv run mkdocs build --strict`：成功；输出了仓库现有未纳入导航的 prototype 页面提示。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 1` 与 `--item 2`：真实 CLI 通过独立 HOME、临时 worktree 与 SQLite 分项运行；探针不写共享 `.git/config`。
- `uv run pytest --no-testmon -q tests/test_delivery_continuation.py::test_live_claim_blocks_recovery`：1 passed，仅为 rv-3 的单位级局部证据。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv3_recovery_cli_probe.py`：预览 exit 10；接管方新提交后旧 plan exit 5；fresh process 返回 `request_human`，SQLite 回读 executions=1、attempts=0。输出见 `rv-3-cli-takeover-evidence.txt`。
- `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：manifest 三条命令复跑 3/3 passed；这不把 rv-3 部分 oracle 提升为完整通过，因为评论丢回执仍未实测。
- `uv run pytest --no-testmon -q tests/test_recover_publish.py tests/test_delivery_continuation.py tests/test_recovery_plan.py tests/test_workflow_cli_recovery.py`：本轮尚未执行。
- `uv run mkdocs build --strict`：成功；只有仓库现有 prototype 页面未加入导航的提示。
- 探针中的 stale plan 控制：移除已通过检查的 `worktree_digest`、增加未跟踪内容、创建新 Git commit 后分别应用旧计划；退出码依次为 5、5、5。耗尽监督预算的应用退出码为 4，已有修复记录数未增加。
- 定向续跑测试确认调用顺序为 `evidence` → `commit` → `verifier` → `publish`，已通过的 check 不重跑。
- 当前证据尚不包含两次真实计划确认、远端 Issue 标签写入、PR 草稿回读、监督服务调用或评论丢回执；没有对真实 GitHub 执行写操作。

## RV 状态

rv-1 和 rv-2 的本地真实入口反例已有可复查记录，但 PRD 要求的完整接续与远端状态复核未完成；rv-3 已有预览后接管的真实 CLI 负控，隔离 forge 评论丢回执与权限分支仍未执行，rv-1 主演示视频也尚未录制。所有 PRD 验收框保持未勾选，独立 verifier 仍需另行运行。本报告不代表 PRD 已通过或可接受。

## Recovery attempt 11 · 最终 manifest 与本地增量门禁

最终版 `evidence.json` 以三个独立命令复跑，`uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 报告 3/3 passed；逐项记录见 `rv-1-manifest-replay.md`、`rv-2-manifest-replay.md`、`rv-3-manifest-replay.md`。`CI=1 just test` 绕过有效标记，full lint 通过，267 个增量测试文件中 5,512 项通过；原始运行概要见 `rv-1-full-test-run.md`。这些机器证据不覆盖 rv-1 双次远端接续/草稿回读、rv-2 真实监督服务、rv-3 评论丢回执与权限分支，也不实现 FR-4 安全批量。

## Recovery attempt 13 · 当前 manifest 重放与实现状态

当前执行 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际复跑 3/3（35.4s / 18.9s / 10.2s）；逐项记录分别为 `rv-1-manifest-replay.md`、`rv-2-manifest-replay.md`、`rv-3-manifest-replay.md`。只读 GitHub 回读显示 Issue #784 open 且带 `agent/running`。本轮重新核对后确认批量 apply 仍整体拒绝，未实现安全步骤契约、选项文件或逐项回执；此前已授权的状态化 `gh` 替身评论丢回执场景仍未执行。局部 manifest 通过不代表 FR-4 或完整 §7.6 通过。

## Recovery attempt 8 · 当前阻塞核对

本轮重跑 rv-1 隔离 CLI 探针首次返回 stale-plan 负控结果；重复采集的一次进程长时间无输出后被中止，不计为通过。隔离 HOME 下 `gh auth status` 返回 1（未登录），原始输出见 `rv-1-apply-plan-blocker.txt`。因此没有执行远端双次确认、草稿回读或独立验证等待，也没有对 GitHub 发写请求。最终实际重放 manifest，3/3 命令通过（81.3s / 12.4s / 19.6s）；item 1 内的 `just test-core` 为 277 passed。`--all-failed --safe-only --apply-plan` 仍在入口返回权限拒绝；代码没有安全步骤契约、预览三元组选项文件、逐项锁内复查或逐项回执，不能把拒绝算成 FR-4 完成。

补跑真实批量命令后观察到 `permission_denied` / exit 4，逐项输出见 [rv-3 批量边界](rv-3-batch-apply-boundary.txt)。该行为只证实未知安全步骤不会被派发。

`just test` 本轮命中有效标记并跳过测试，未计为测试通过；`uv run mkdocs build --strict` 成功，日志仅提示既有 prototype 页面未纳入 nav 与一个既有失效锚点。

## Recovery attempt 6 · 本轮实际结果

重新运行 rv-1、rv-2、rv-3 的隔离真实 CLI 探针并刷新对应原始输出；随后 manifest 自检为 3/3 passed。`just test-core` 实际运行 277 passed in 30.59s。`just test` 返回已有有效标记并跳过，本轮不计为通过证据。探针验证范围及外部限制见[验证计划](P0-FEAT-20261226-235503-issue-recovery-plan.verification-plan.md#recovery-attempt-6--当前复核)。

## Recovery attempt 7 · 本轮实际结果

核对发现探针位于证据目录的 `scripts/` 子目录；浅层文件列表未显示它们，但文件存在且可执行。重放 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`，rv-1、rv-2、rv-3 命令均通过（3/3）。随后直接执行 `just test-core`，277 passed in 21.76s；输出见 `rv-1-core-test-run.md`，manifest item 1 已纳入该命令和文件。

该结果只证明三条 manifest 命令可重放以及当前 core 快速回归通过。rv-1 双次真实 apply-plan 与草稿回读、rv-2 完整监督服务入口、rv-3 评论落库后丢回执/权限分支、主演示、安全批量契约和独立 verifier 仍未完成。再次执行 `just test` 时它命中有效标记并跳过测试，因此不计为本轮通过证据。验收项仍全部未勾选。

## Recovery attempt 10 · 当前工作树复核

- 首轮 `uv run pytest -q tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py` 受项目默认 `pytest-testmon` 选择影响，结果为 `189 deselected`，未执行测试，不计通过。按 `docs/ai-standards/testing.md` 使用 `--no-testmon` 后，三文件真实运行 `189 passed in 24.38s`；原始 stdout 见 `rv-1-recovery-tests.txt`。manifest item 1 加入此命令及 stdout 断言：必须包含 ` passed` 且不得出现 `deselected`。
- 重放 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：item 1、2、3 均通过（51.9s / 19.3s / 62.2s），manifest 自检 3/3 passed。item 3 输出说明评论丢回执仍未执行；safe-only 批量拒绝仅证明 fail-closed。
- `just test` 实际读取现有有效标记后跳过测试，本轮不计为完整测试通过。`uv run mkdocs build --strict` 成功；仍提示原型页面未纳入 nav 与 `ai-pr.md` 指向 `agent-runner.md` 的锚点不存在。`git diff --check` 通过。
- 通过只读 GitHub Issue 查询确认 #784 仍为 open，带 `agent/running`、`status/backlog` 标签；未向 GitHub 发起写入。
- 实际代码回归通过不补足 PRD 真实行为缺口：rv-1 两次远端 apply-plan、原草稿回读和独立验证等待，rv-2 真实监督入口，rv-3 隔离 forge 的评论保存后丢回执/权限分支，FR-4 安全批量实现、主演示及独立 verifier 均未完成。Acceptance Checklist 保持未勾选，验收状态仍为 `⏸️ 验证阻塞`。
