# Human review checklist — Issue #595

**Human decision:** 审阅本轮 nightly cleanup 的 docs scope 交付（20 个 first-parent 提交的行为级检查 + 30 处文档修复），以及为通过交付门禁而做的 worktree 脚本 bash 3.2 兼容性修复，决定是否合并本轮 Draft PR 并关闭 Issue #595。

**Issue:** https://github.com/ZataZhang/keda/issues/595

## 本轮范围（triage 结果）

- **CI** `not triggered`：Issue 声明 `last_ci_status=success`。（观察：独立的 `Install smoke` workflow 在 `main` 上结论为 `failure`，原因是两个 macOS job 被 `cancelled`；未选为 scope，仅记录。）
- **refactor** `checked, no actionable difference`：`just lint --reuse` 的 jscpd 与 pylint duplicate-code 均 Passed。
- **docs** `checked, findings` ← **本轮 scope**。
- **deps** `trigger met but skipped`：outdated 87 > 5，但 lockfile 最近改动在 2026-12-07，落在 7 天冷却期内。

## 检查范围与进度

- 固定上界 `head_sha=0f7a10d4903f9b33f4d19d99a761e5d3da2fef13`（base `main`，本地与远端一致）。
- 起点：上一轮（Issue #577 / PR #583）记录**无有效 `checked_through_sha`**（自 #478 起缺失），并点名 16 个未查提交 `b86ae014..af0996bb` 与部分检查的 `8e5c2675`。本轮沿用该记录，**未重置为首次运行**。
- 本轮按 first-parent 顺序检查最早的 20 个待查提交：`b86ae014`、`3c2ab5f0`、`81ac39ac`、`5453b638`、`e27fc682`、`d93b958e`、`bbfc4922`、`872c0d9a`、`8e69b193`、`7a620b5e`、`a82aa8e4`、`d6fb9caa`、`5c7c5f5e`、`40365f6e`、`80c4fc6f`、`af0996bb`、`f4c0834a`、`63e379a3`、`91b15728`、`d1845eda`（均含合并结果 diff），并补完 `8e5c2675` 的 workflow 执行内部状态迁移与持久化检查。
- 检查点**未推进**：`b86ae014` 以下的历史范围仍未确认，本轮不声称覆盖。

## Changes and evidence

文档与 skill 参考共 12 个文件、30 处修复（docs-only）；另有 2 个 worktree 脚本的兼容性修复见下节「交付门禁失败修复」。

- `docs/ai-standards/tooling.md`：`just worktree --prune` 默认（不带 `--force`）现在也会删除「未并入 base、但提交可由 remote-tracking ref 到达、无活动 upstream、未被 worktree 检出」的本地分支引用，原文「未合并或状态不明时保留」已不成立。
- `docs/guides/configuration.md` + `docs/getting-started.md`：新增 `WORKTREE_SKIP_SUBMODULES` 与 submodule 检出步骤（失败即终止创建）。
- `docs/guides/agent-runner.md`：
  - 运行账本新增第二个写入方（监控同步回写 `trigger=monitor_sync` / `agent=github-sync` / `outcome=completed|closed`）及其对耗时统计、完成率、反复未完成清单的影响；
  - `agent/supervising` 尚无监督动作时为 `waiting` / `waiting_reason=supervisor`（界面「待再次检查」）；
  - 「未收口生命周期会话 → 运行中」需该 Issue 仍在监控快照内；
  - `needs_human` 交接会把 Issue 切到 `agent/blocked`（`FATAL_STATE` 除外）；
  - 草稿 PR 旧 UNKNOWN 操作的自动对账/补发；
  - 合并队列 rebase 只读主检出 PRD、PRD 锚点异常也走 Rebase Failed；
  - `kc handoff --preset` 当前执行路径不生效；
  - CLI 每条 Issue 收尾与 `kc recover` 会推一次单卡定向刷新；
  - 20 秒 ETag 轮询按标签字面量判定、每轮最多 20 个目标、间隔不可配置；
  - 已脱离快照 Issue 的回写读取不受「最多补扫 20 个」限制，且只判「已关闭」；
  - Draft PR 目标仓库由 `github_repo` / 首个可解析远端决定，不由 `git.remote` 决定（以代码块前的提示段落说明，避免改动 `kc init` 生成样例本身）；
  - 调用标记新增 `effort_requested=`、`model_config_snapshot` 新增 `reasoning_effort`、`rows[]` 新增 `requested_reasoning_effort`。
- `docs/api/references.md`：补 `waiting_reason=supervisor` 与快照内前提。
- `docs/guides/configurable-workflows.md` + skill `references/workflow.md`：workflow-runs 列表参数与默认值、`respond` 的 404/409 语义、`run`/`respond` 退出码（`needs_reconciliation`/`cancelled` 目前也返回 0）、`wait.human_review` 无到期时间。
- `docs/guides/lifecycle-agent-matrix.md`：合并队列 rebase 也是 `supervisor` 的消费点。
- `docs/guides/dataset-export.md`：`--sample-id` 不做排除过滤、`calibration/` 缺失会让归档提交中止、`run_completed` 可能来自监控回写。
- `docs/dev/evaluation-ablation.md`：题库当前共 11 题。
- `tests/guards/README.md`：补 `test_prune_worktree_branches.py` 与 `test_worktree_submodule_init.py` 两行守卫清单。
- skill `references/watch.md`：示例行与字段表补 `effort_requested=` / `reasoning_effort`。

每处修复都在主会话按生产入口复核过源码证据（`git diff <sha>^1 <sha>` + 逐符号追踪），不是照搬只读审查结论。

## 交付门禁失败修复（`just test all`）

首次提交前验证在 `tests/guards/shared/test_prune_worktree_branches.py::test_remote_copy_branch_deletes_only_local_ref` 失败：
`scripts/shared/worktree/merge.sh: line 485: branch_name\xef: unbound variable`。

- **根因**：`merge.sh` 用 `#!/usr/bin/env bash`。`merge.sh:485` 的 `echo "… $branch_name；远端引用 …"` 中，未加花括号的 `$branch_name` 紧跟全角分号 `；`（UTF-8 首字节 `0xEF`）。在 macOS 系统 bash 3.2（`/bin/bash`）下该字节被并入变量名，`set -u` 直接报未绑定变量；在 Homebrew bash 5.3 下解析正常，因此是否复现取决于 `env bash` 解析到哪个 bash。已用 `PATH="/usr/bin:/bin:/opt/homebrew/bin:$PATH"` 稳定复现（1 failed, 10 passed）。
- **修复**：把紧跟非 ASCII 字符的展开改成花括号形式，输出文本完全不变：`merge.sh:485`（`${branch_name}` / `${mirror_remote_ref}`），并修掉同类隐患 `create.sh:112`、`create.sh:693`、`create.sh:718`（`${configured_strategy}` / `${source_name}`）。未改任何逻辑、未改守卫测试。
- **验证**：`scripts/shared/worktree/` 下该模式扫描结果为 0；`PATH="/usr/bin:/bin:/opt/homebrew/bin:$PATH" uv run pytest tests/guards/shared/test_prune_worktree_branches.py tests/guards/shared/test_worktree_submodule_init.py -q --no-testmon` — `15 passed`（修复前同命令 1 failed, 10 passed）。
- **同类未修（超出本次范围）**：`scripts/diagnostics/check_claude_code.sh:216,253` 与 `scripts/shared/just/restart_console.sh:30` 存在同一模式，但不在本轮交付路径上，未改动。

## Commands run and results

- `just lint --reuse` — 通过（jscpd、pylint duplicate-code、architecture、guidelines consistency、max file lines）。
- `uv run mkdocs build --strict` — 通过。
- `uv run pytest tests/test_kedacode_operator_skill.py -q --no-testmon` — `30 passed`。
- `uv run python hooks/shared/check_guidelines_consistency.py` — 通过。
- `git diff --check` — 通过。
- `just test all` — 见本轮最终验证结果（修复前 1 failed / 6236 passed）。
- 2026-12-11 修复时间夹具后：`tests/test_agent_runner_console_api.py` — `46 passed`；冻结 `2026-12-11 22:30 UTC` 的边界回归通过。本机全量 `just test` 仍受 PTY 资源限制（29 个 `out of pty devices`），待 CI 复核；夹具修复提交 `b12d00e0`。
- 浏览器冒烟：未运行，本轮不涉及路由、鉴权或页面行为。

## Remaining unverified / 遗留

- **两个代码缺陷（本轮只记录、未修，已建开放跟踪）**：
  - `scripts/shared/view/zview` 向 `launch.py` 传 `--global`，而 `launch.py` 不接受该参数（实测 `unrecognized arguments: --global`，exit 2），该入口当前不可用 — 跟踪 #598；
  - `src/backend/core/use_cases/pr_supervisor_repair.py` 调用 `publish_validation_evidence_best_effort(...)` 时未传必填 keyword-only `head_sha`，`TypeError` 被外层 `except Exception` 吞成告警，post-PR 修复后的证据刷新实际从不执行 — 跟踪 #599。
- `docs/guides/agent-runner.md` 第 655 行起的 ```toml 代码块缺少收尾围栏，导致其后约 110 行（含「Agent 执行超时」小节与表格）被渲染成代码块；属既存缺陷、不在本轮 20 提交范围内，未修改。
- `src/backend/core/shared/models/runtime_task.py` 中 `waiting_reason` 的 docstring 与前端 `types.ts` 仍缺 `supervisor`（生产文件，本轮不改）。
- `docs/ai-standards/alembic.md` 未列入 `mkdocs.yml` 导航（既存，超出本轮范围）。
- 文档检查点未推进；`b86ae014` 以下的历史范围仍未确认。

## Next human action

审阅本轮 Draft PR 的 30 处文档修复与 4 行 worktree 脚本兼容性修复；两个代码缺陷已建开放跟踪：#598（zview）与 #599（head_sha），不在本 PR 范围内修复。合并 PR 不代表全量 docs 同步完成——剩余历史范围由后续 nightly 继续携带。

## Issue 关闭条件

本轮所选 scope（docs）已交付：20 个待查提交完成行为级检查、发现已修复或已记录、文档构建与守卫通过。合并后即可关闭 Issue #595；未修的代码缺陷已由 #598 / #599 追踪，与未确认的历史范围一样不阻塞关闭，仍由后续任务继续携带。
